# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public Creator endpoints run their workers inside Runtime."""

from contextlib import aclosing
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError
from redis.exceptions import RedisError
from starlette.responses import JSONResponse

from contracts.agent import NL2AgentRunRequest, NL2SkillRunRequest
from contracts.agentos import BODY_KEY, PRINCIPAL_KEY, AgentOperation
from contracts.creator_ingress import CreatorIngressRequest, CreatorPromptAction
from contracts.errors.exceptions import (
    AgentDraftEditError, RuntimeCoordinationUnavailableError, RuntimeServiceTimeoutError, RuntimeServiceUnavailableError,
)
from gateway.identity.context import trusted_identity
from infrastructure.agent_output.stream import ClosingStreamingResponse
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.redis.creator_ingress import creator_stream_bus
from runtime.agentos.conversation_ingress import _management_client
from infrastructure.redis.nl2agent_state import ResourceScope, ResourceStateError
from runtime.agentos.creator_ingress import start_creator_observation
from runtime.agentos.creator_local import open_transient_creator
from runtime.agentos.creator_resume import open_creator_resume
from runtime.agentos.creator_turn import open_persisted_skill
from runtime.agentos.nl2agent_prompt import apply_creator_prompt_action

router = APIRouter()


async def _create(creation, kind, resume):
    identity = trusted_identity()
    if identity is None or identity["kind"] != "session":
        raise HTTPException(status_code=401, detail="Unauthorized")
    actor = ServicePrincipal(identity["user_id"], identity["tenant_id"])
    language = identity.get("language") or "zh"
    if resume or creation.resume_message_id is not None:
        return await open_creator_resume(creation, kind, actor)
    if kind == "skill":
        if creation.persist_history:
            return await open_persisted_skill(creation, actor, language)
        return await open_transient_creator(creation, kind, actor, language)
    if not creation.persist_history and creation.conversation_id is None:
        return await open_transient_creator(creation, kind, actor, language)
    bridge_id = uuid4().hex
    producer = None
    try:
        async with creator_stream_bus(bridge_id, actor) as bus:
            await bus.mark_writer(preparing=True)
        producer = start_creator_observation(bridge_id, actor)
        payload = CreatorIngressRequest(
            bridge_id=bridge_id,
            kind=kind,
            request=creation.model_dump(mode="json", exclude_unset=True),
            language=language,
        )
        projection = await _management_client().project_creator_run(payload, actor.user_id, actor.tenant_id)
    except (RedisError, RuntimeCoordinationUnavailableError, RuntimeServiceTimeoutError, RuntimeServiceUnavailableError):
        if producer is not None:
            producer.cancel()
        return JSONResponse(
            status_code=503, headers={"Retry-After": "1"},
            content={
                "code": "RUNTIME_COORDINATION_UNAVAILABLE",
                "message": "Runtime coordination is unavailable.", "retryable": True,
            },
        )

    if producer is not None and projection.status_code != 200:
        producer.cancel()

    async def frames():
        async with aclosing(projection.body_iterator) as upstream:
            async for frame in upstream:
                yield frame

    return ClosingStreamingResponse(
        frames(), status_code=projection.status_code, headers=projection.headers, background=projection.background,
    )


@router.post("/agent/nl2agent/run")
async def run_agent_creator(creation: NL2AgentRunRequest, resume: bool = False):
    return await _create(creation, "agent", resume)


@router.post("/skills/nl2skill/run")
async def run_skill_creator(creation: NL2SkillRunRequest, resume: bool = False):
    return await _create(creation, "skill", resume)


@router.post(AgentOperation.APPLY_CREATOR_PROMPT.value, include_in_schema=False)
async def apply_prepared_creator_prompt(request: Request):
    """Apply a card after Creator orchestration admits its confirmation turn."""
    actor = request.scope.get(PRINCIPAL_KEY)
    if actor is None:
        raise HTTPException(status_code=401, detail={"code": "AGENTOS_UNAUTHORIZED"})
    try:
        payload = CreatorPromptAction.model_validate_json(request.scope[BODY_KEY])
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_REQUEST"}) from exc

    scope = ResourceScope(actor.tenant_id, actor.user_id, payload.agent_id, str(payload.conversation_id), payload.run_id)
    if not isinstance(payload.action, str):
        raise HTTPException(status_code=409, detail={"code": "invalid_prompt_action", "retryable": False})
    try:
        return await apply_creator_prompt_action(
            scope, payload.action, payload.data, resume_confirmation=payload.resume_confirmation,
        )
    except ResourceStateError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "retryable": exc.retryable}) from exc
    except AgentDraftEditError as exc:
        status = {"agent_not_found": 404, "agent_read_only": 403, "agent_deleted": 403}.get(exc.code, 400)
        raise HTTPException(status_code=status, detail={"code": exc.code}) from exc
