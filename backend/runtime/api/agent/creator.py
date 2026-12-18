# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public Creator endpoints run their workers inside Runtime."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from contracts.agent.requests import NL2AgentRunRequest, NL2SkillRunRequest
from agentos.protocol import BODY_KEY, PRINCIPAL_KEY, AgentOperation
from agentos.ingress.creator import CreatorPromptAction
from contracts.errors.exceptions import AgentDraftEditError
from permission.identity.context import trusted_identity
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.redis.nl2agent_state import ResourceScope, ResourceStateError
from runtime.agentos.creator.local import open_transient_creator
from runtime.agentos.creator.resume import open_creator_resume
from runtime.agentos.creator.turn import open_persisted_creator
from runtime.agentos.nl2agent.prompt import apply_creator_prompt_action

router = APIRouter()


async def _create(creation, kind, resume):
    identity = trusted_identity()
    if identity is None or identity["kind"] != "session":
        raise HTTPException(status_code=401, detail="Unauthorized")
    actor = ServicePrincipal(identity["user_id"], identity["tenant_id"])
    language = identity.get("language") or "zh"
    if resume or creation.resume_message_id is not None:
        return await open_creator_resume(creation, kind, actor)
    if creation.persist_history:
        return await open_persisted_creator(creation, kind, actor, language)
    return await open_transient_creator(creation, kind, actor, language)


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
