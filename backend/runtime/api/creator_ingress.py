# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public Creator endpoints run their workers inside Runtime."""

from contextlib import aclosing
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from redis.exceptions import RedisError
from starlette.responses import JSONResponse, StreamingResponse

from contracts.agent import NL2AgentRunRequest, NL2SkillRunRequest
from contracts.creator_ingress import CreatorIngressRequest
from contracts.errors.exceptions import RuntimeCoordinationUnavailableError, RuntimeServiceTimeoutError, RuntimeServiceUnavailableError
from gateway.identity.context import trusted_identity
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.redis.creator_ingress import creator_stream_bus
from runtime.agentos.conversation_ingress import _management_client
from runtime.agentos.creator_ingress import start_creator_observation

router = APIRouter()


class CreatorStreamResponse(StreamingResponse):
    async def stream_response(self, send):
        try:
            await super().stream_response(send)
        finally:
            await self.body_iterator.aclose()


async def _create(creation, kind, resume):
    identity = trusted_identity()
    if identity is None or identity["kind"] != "session":
        raise HTTPException(status_code=401, detail="Unauthorized")
    actor = ServicePrincipal(identity["user_id"], identity["tenant_id"])
    bridge_id = uuid4().hex
    producer = None
    try:
        if not resume:
            async with creator_stream_bus(bridge_id, actor) as bus:
                await bus.mark_writer(preparing=True)
            producer = start_creator_observation(bridge_id, actor)
        payload = CreatorIngressRequest(
            bridge_id=bridge_id,
            kind=kind,
            request=creation.model_dump(mode="json", exclude_unset=True),
            language=identity.get("language") or "zh",
            resume=resume,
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

    return CreatorStreamResponse(
        frames(), status_code=projection.status_code, headers=projection.headers, background=projection.background,
    )


@router.post("/agent/nl2agent/run")
async def run_agent_creator(creation: NL2AgentRunRequest, resume: bool = False):
    return await _create(creation, "agent", resume)


@router.post("/skills/nl2skill/run")
async def run_skill_creator(creation: NL2SkillRunRequest, resume: bool = False):
    return await _create(creation, "skill", resume)
