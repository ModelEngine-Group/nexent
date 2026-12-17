# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorize creator requests and project observer frames sent by Runtime."""

from contextlib import aclosing

from anyio import CancelScope
from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError
from starlette.responses import StreamingResponse

from contracts.agent import NL2AgentRunRequest, NL2SkillRunRequest
from agentos.protocol import MAX_REQUEST_BYTES, ManagementOperation
from agentos.creator_ingress import CreatorIngressRequest
from contracts.roles import roles_from_record
from infrastructure.redis.creator_ingress import creator_stream_bus
from management.api.agent.creator.routes import open_nl2agent_response
from management.api.system.agentos_request import read_agentos_callback
from management.api.skill.creation import open_nl2skill_response
from management.db.identity.user_tenant import get_user_tenant_in_tenant
from management.services.agent.creator.draft_commands import apply_owned_prompt
from infrastructure.agent_output.creator_stream import bind_creator_trajectory
from nexent.core.concurrency import run_blocking
from permission.rbac import has_permission

router = APIRouter()
CREATOR_APIS = {
    "agent": (NL2AgentRunRequest, open_nl2agent_response),
    "skill": (NL2SkillRunRequest, open_nl2skill_response),
}


@router.post(ManagementOperation.PREPARE_CREATOR_RUN.value, include_in_schema=False)
async def project_creator_run(request: Request):
    payload, actor = await read_agentos_callback(
        request, ManagementOperation.PREPARE_CREATOR_RUN, CreatorIngressRequest, max_bytes=MAX_REQUEST_BYTES,
    )
    membership = await run_blocking(
        "creator-runtime-permission", get_user_tenant_in_tenant, actor.user_id, actor.tenant_id,
        lane="control-io", owner="management",
    )
    permission = f"{payload.kind}:create"
    try:
        allowed = has_permission(roles_from_record(membership), permission)
    except ValueError:
        allowed = False
    if not allowed:
        raise HTTPException(status_code=403, detail=f"Missing required permission: {permission}")
    schema, open_projection = CREATOR_APIS[payload.kind]
    try:
        creation = schema.model_validate(payload.request)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_REQUEST"}) from exc

    async def read_runtime(snapshot, user_id, tenant_id):
        scoped = bind_creator_trajectory(snapshot, user_id, tenant_id)
        async with creator_stream_bus(payload.bridge_id, actor) as bus:
            await bus.publish_plan(scoped)

        async def observer():
            async with creator_stream_bus(payload.bridge_id, actor) as bus:
                try:
                    async with aclosing(bus.read_observer()) as frames:
                        async for frame in frames:
                            yield frame
                finally:
                    with CancelScope(shield=True):
                        await bus.stop()

        return StreamingResponse(observer(), media_type="text/event-stream")

    prompt_options = {"apply_prompt": apply_owned_prompt} if payload.kind == "agent" else {}
    projected = await open_projection(
        creation, actor, payload.language, resume=payload.resume, open_response=read_runtime, **prompt_options,
    )
    if projected.status_code != 200 or payload.resume:
        return projected

    source = projected.body_iterator

    async def relay():
        completed = False
        try:
            async with aclosing(source) as events:
                async for event in events:
                    yield event
            completed = True
        finally:
            # A disconnected browser must not interrupt a history-backed Creator.
            if completed or not creation.persist_history:
                with CancelScope(shield=True):
                    async with creator_stream_bus(payload.bridge_id, actor) as bus:
                        await bus.stop()

    projected.body_iterator = relay()
    return projected
