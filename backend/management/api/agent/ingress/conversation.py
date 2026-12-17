# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management half of direct Runtime conversation admission."""

from anyio import CancelScope
from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError as RequestValidationError
from redis.exceptions import RedisError
from starlette.responses import JSONResponse

from contracts.agent import AgentRequest
from agentos.protocol import (
    MAX_REQUEST_BYTES,
    AgentLegacyResume,
    AgentResume,
    AgentRunReference,
    CompatibilityConversationRun,
    CursorlessConversationResume,
    DebugConversationIngress,
    ManagementOperation,
    PreparedConversationIngress,
    WorkbenchDebugSkillLookup,
)
from contracts.constants.environment import ENABLE_AGENT_WORKBENCH
from contracts.errors.exceptions import RunModelControlsError, WorkbenchError
from agentos.errors import RuntimeServiceUnavailableError
from infrastructure.agent_output.agentos_events import debug_preparation_events
from infrastructure.rdb.agent_admission import AdmissionScopeError
from infrastructure.redis.workbench_debug_grant import (
    WorkbenchDebugGrantUnavailable,
    release_workbench_debug_grant,
)
from management.api.system.agentos_request import read_agentos_callback
from management.services.agent.prepared import turn as prepared_turn
from management.services.agent.conversation.submission import submit_conversation
from management.services.agent.preparation.evaluation_snapshot import (
    prepare_debug_snapshot,
)
from management.services.agent.runtime.client import (
    _agentos_client,
    grant_prepared_debug,
)
from nexent.core.concurrency import run_blocking

router = APIRouter()


@router.post(ManagementOperation.PREPARE_CONVERSATION.value, include_in_schema=False)
async def prepare_conversation(request: Request):
    payload, actor = await read_agentos_callback(
        request, ManagementOperation.PREPARE_CONVERSATION, CompatibilityConversationRun, max_bytes=MAX_REQUEST_BYTES,
    )
    try:
        agent_request = AgentRequest.model_validate(payload.request)
    except RequestValidationError as exc:
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_REQUEST"}) from exc
    if (payload.resume or agent_request.is_debug or payload.claimed_run_id is not None
            or payload.invocation is not None or payload.user_message != "new"):
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_REQUEST"})
    if not prepared_turn.is_prepared_candidate(payload, agent_request):
        if (agent_request.conversation_id and agent_request.conversation_id > 0
                and await prepared_turn.find_pending_turn(agent_request.conversation_id, actor.user_id, actor.tenant_id)):
            raise prepared_turn.active_turn_conflict()
        raise HTTPException(status_code=422, detail="Agent resources could not be prepared for AgentOS")
    if agent_request.entrypoint == "workbench" and not ENABLE_AGENT_WORKBENCH:
        raise HTTPException(status_code=404, detail={"code": "WORKBENCH_DISABLED"})

    return await stage_authorized_conversation(payload, agent_request, actor)


async def stage_authorized_conversation(payload, agent_request, actor, *, northbound=False, created=False):
    async def prepare(claimed, user_id, tenant_id):
        staged = await prepared_turn.stage_conversation_turn(
            claimed, agent_request, user_id, tenant_id, find_active_run=_agentos_client().find_active_run,
            **({"metadata_from_northbound": True} if northbound and agent_request.metadata is not None else {}),
            **({"northbound_run": True} if northbound else {}),
        )
        if staged is None:
            await prepared_turn.reject_unstaged_turn(claimed, user_id, tenant_id)
            raise HTTPException(status_code=422, detail="Agent resources could not be prepared for AgentOS")
        result = PreparedConversationIngress(
            snapshot=staged.snapshot, created=staged.created or created,
            opening_events=prepared_turn.conversation_opening_events(staged.workbench, staged.knowledge),
            workbench_version=staged.workbench.version if staged.workbench is not None else None,
        )
        return JSONResponse(result.model_dump(mode="json"), headers={"Cache-Control": "no-store"})

    return await submit_conversation(
        prepared_turn.with_submission_key(payload), actor.user_id, actor.tenant_id, prepare,
        include_claim_headers=not northbound and (agent_request.entrypoint != "workbench" or payload.idempotency_key is not None),
    )


@router.post(ManagementOperation.CONFIRM_CONVERSATION.value, include_in_schema=False)
async def confirm_conversation(request: Request):
    reference, actor = await read_agentos_callback(
        request, ManagementOperation.CONFIRM_CONVERSATION, AgentRunReference,
    )
    turn = await _read_turn(reference, actor)
    if turn is None:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"})
    try:
        confirmed = await prepared_turn.confirm_conversation_turn(turn, _agentos_client())
    except RuntimeServiceUnavailableError as exc:
        raise HTTPException(status_code=503, detail={"code": "AGENTOS_ADMISSION_UNAVAILABLE"}) from exc
    return JSONResponse(confirmed.reference.model_dump(mode="json"), headers={"Cache-Control": "no-store"})


@router.post(ManagementOperation.PROJECT_CONVERSATION.value, include_in_schema=False)
async def project_conversation(request: Request):
    reference, actor = await read_agentos_callback(
        request, ManagementOperation.PROJECT_CONVERSATION, AgentRunReference,
    )
    turn = await _read_turn(reference, actor)
    if turn is not None:
        if turn.assistant_message_id is None:
            raise HTTPException(status_code=409, detail={"code": "AGENTOS_ADMISSION_NOT_CONFIRMED"})
        await prepared_turn.finish_conversation_projection(turn, _agentos_client())
    return JSONResponse({}, headers={"Cache-Control": "no-store"})


@router.post(ManagementOperation.RESOLVE_CURSORLESS_CONVERSATION.value, include_in_schema=False)
async def resolve_cursorless_conversation(request: Request) -> CursorlessConversationResume:
    payload, actor = await read_agentos_callback(
        request, ManagementOperation.RESOLVE_CURSORLESS_CONVERSATION, AgentLegacyResume,
    )
    client = _agentos_client()
    current = await prepared_turn.resolve_cursorless_resume(
        payload.conversation_id, actor.user_id, actor.tenant_id, client,
    )
    if current == prepared_turn.store.NO_ASSISTANT_MESSAGE:
        return CursorlessConversationResume(kind="empty")
    if isinstance(current, str):
        return CursorlessConversationResume(kind="settled", status=current)
    if current is not None:
        if current.assistant_message_id is None:
            return CursorlessConversationResume(kind="pending")
        return CursorlessConversationResume(kind="prepared", cursor=AgentResume(**current.reference.model_dump()))
    replay = await prepared_turn.find_legacy_resume_cursor(
        payload.conversation_id, actor.user_id, actor.tenant_id, client,
    )
    if replay is not None:
        cursor, last_unit = replay
        return CursorlessConversationResume(kind="legacy", cursor=cursor, last_unit=last_unit)
    return CursorlessConversationResume(kind="fallback")


@router.post(ManagementOperation.REJECT_CONVERSATION.value, include_in_schema=False)
async def reject_conversation(request: Request):
    reference, actor = await read_agentos_callback(
        request, ManagementOperation.REJECT_CONVERSATION, AgentRunReference,
    )
    turn = await _read_turn(reference, actor)
    if turn is not None:
        await run_blocking(
            "agentos-reject-prepared-turn", prepared_turn.store.close_turn, turn, only_unconfirmed=True,
            lane="control-io", owner="management",
        )
    return JSONResponse({}, headers={"Cache-Control": "no-store"})


@router.post(ManagementOperation.PREPARE_DEBUG_CONVERSATION.value, include_in_schema=False)
async def prepare_debug_conversation(request: Request) -> DebugConversationIngress:
    payload, actor = await read_agentos_callback(
        request, ManagementOperation.PREPARE_DEBUG_CONVERSATION, CompatibilityConversationRun, max_bytes=MAX_REQUEST_BYTES,
    )
    try:
        agent_request = AgentRequest.model_validate(payload.request)
    except RequestValidationError as exc:
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_REQUEST"}) from exc
    if (not agent_request.is_debug or payload.resume or payload.idempotency_key is not None
            or payload.claimed_run_id is not None or payload.invocation is not None or payload.user_message != "new"):
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_REQUEST"})
    if agent_request.entrypoint == "workbench" and not ENABLE_AGENT_WORKBENCH:
        raise HTTPException(status_code=404, detail={"code": "WORKBENCH_DISABLED"})
    try:
        prepared = await prepare_debug_snapshot(
            agent_request, actor.user_id, actor.tenant_id, language=payload.language, timezone=payload.timezone,
        )
    except RunModelControlsError as exc:
        status = {"model_not_available": 404, "model_unavailable": 409, "model_type_invalid": 400}.get(exc.code, 422)
        raise HTTPException(status_code=status, detail=exc.to_detail()) from exc
    except WorkbenchError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code}) from exc
    if prepared is None:
        raise HTTPException(status_code=422, detail="Agent resources could not be prepared for AgentOS")
    with CancelScope(shield=True):
        grant = await grant_prepared_debug(prepared, actor.user_id, actor.tenant_id)
    return DebugConversationIngress(
        snapshot=prepared.payload,
        opening_events=debug_preparation_events(prepared),
        grant=grant,
        preserve_image_grant=any(
            binding.tool_id == "ind_aidp_search" and binding.version == "4" for binding in prepared.payload.resource.tools
        ),
    )


@router.post(ManagementOperation.RELEASE_DEBUG_CONVERSATION.value, include_in_schema=False)
async def release_debug_conversation(request: Request):
    scope, actor = await read_agentos_callback(
        request, ManagementOperation.RELEASE_DEBUG_CONVERSATION, WorkbenchDebugSkillLookup,
    )
    try:
        await run_blocking(
            "release-workbench-debug-grant", release_workbench_debug_grant, scope, actor,
            lane="control-io", owner="management",
        )
    except (RedisError, WorkbenchDebugGrantUnavailable) as exc:
        raise HTTPException(status_code=503, detail={"code": "AGENTOS_WORKBENCH_SCOPE_UNAVAILABLE"}) from exc
    return {}


async def _read_turn(reference, actor):
    try:
        return await run_blocking(
            "agentos-prepared-turn", prepared_turn.store.read_prepared_turn, reference, actor.user_id,
            actor.tenant_id, lane="control-io", owner="management",
        )
    except AdmissionScopeError as exc:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"}) from exc
