# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management half of direct Runtime conversation admission."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError as RequestValidationError
from starlette.responses import JSONResponse

from contracts.agent import AgentRequest
from contracts.agentos import (
    MAX_REQUEST_BYTES,
    AgentRunReference,
    CompatibilityConversationRun,
    ManagementOperation,
    PreparedConversationIngress,
)
from contracts.constants.environment import ENABLE_AGENT_WORKBENCH
from contracts.errors.exceptions import RuntimeServiceUnavailableError
from infrastructure.rdb.agent_admission import AdmissionScopeError
from management.api.agentos_request import read_agentos_callback
from management.services.agent import prepared_turn
from management.services.agent.conversation_submission import submit_conversation
from management.services.agent.runtime_client import _agentos_client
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
    if (not prepared_turn.is_prepared_candidate(payload, agent_request)
            or payload.claimed_run_id is not None or payload.invocation is not None or payload.user_message != "new"):
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_REQUEST"})
    if agent_request.entrypoint == "workbench" and not ENABLE_AGENT_WORKBENCH:
        raise HTTPException(status_code=404, detail={"code": "WORKBENCH_DISABLED"})

    async def prepare(claimed, user_id, tenant_id):
        staged = await prepared_turn.stage_conversation_turn(
            claimed, agent_request, user_id, tenant_id, find_active_run=_agentos_client().find_active_run,
        )
        if staged is None:
            await prepared_turn.reject_unstaged_turn(claimed, user_id, tenant_id)
            raise HTTPException(status_code=422, detail="Agent resources could not be prepared for AgentOS")
        result = PreparedConversationIngress(
            snapshot=staged.snapshot, created=staged.created,
            opening_events=prepared_turn.conversation_opening_events(staged.workbench, staged.knowledge),
            workbench_version=staged.workbench.version if staged.workbench is not None else None,
        )
        return JSONResponse(result.model_dump(mode="json"), headers={"Cache-Control": "no-store"})

    return await submit_conversation(
        prepared_turn.with_submission_key(payload), actor.user_id, actor.tenant_id, prepare,
        include_claim_headers=agent_request.entrypoint != "workbench" or payload.idempotency_key is not None,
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


async def _read_turn(reference, actor):
    try:
        return await run_blocking(
            "agentos-prepared-turn", prepared_turn.store.read_prepared_turn, reference, actor.user_id,
            actor.tenant_id, lane="control-io", owner="management",
        )
    except AdmissionScopeError as exc:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"}) from exc
