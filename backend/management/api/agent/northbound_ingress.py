# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Signed preparation, audit and reservation callbacks for Runtime northbound chat."""

import asyncio
import logging
from http import HTTPStatus

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import JSONResponse

from contracts.agentos import (
    MAX_REQUEST_BYTES,
    AgentActiveRun,
    AgentRunReference,
    CompatibilityConversationRun,
    CompatibilityStop,
    ManagementOperation,
    PreparedConversationIngress,
    RunSpecModel,
)
from contracts.authentication import NorthboundContext
from contracts.errors.exceptions import LimitExceededError
from contracts.northbound_chat import (
    NorthboundChatAudit,
    NorthboundChatPreparation,
    NorthboundPreparedChat,
)
from infrastructure.redis.run_state import runtime_state_service
from management.api.agent.conversation_ingress import stage_authorized_conversation
from management.api.system.agentos_request import read_agentos_callback
from management.db.identity.token import log_token_usage
from management.services.northbound import service as northbound
from management.services.agent.prepared import turn as prepared_turn
from management.services.agent.runtime.client import _agentos_client

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post(ManagementOperation.PREPARE_NORTHBOUND_CHAT.value, include_in_schema=False)
async def prepare_northbound_chat(request: Request):
    payload, actor = await read_agentos_callback(
        request, ManagementOperation.PREPARE_NORTHBOUND_CHAT, NorthboundChatPreparation, max_bytes=MAX_REQUEST_BYTES,
    )
    if payload.chat.replay_cursor is not None:
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_REQUEST"})
    ctx = NorthboundContext(request_id="", user_id=actor.user_id, tenant_id=actor.tenant_id, authorization="")
    chat = payload.chat
    try:
        agent_request, created, key = await northbound.prepare_streaming_chat(
            ctx, chat.conversation_id, chat.agent_name, chat.query, attachments=chat.attachments,
            metadata=chat.metadata, tool_params=chat.tool_params, model_id=chat.model_id,
            idempotency_key=payload.idempotency_key, stream_cursor=chat.stream_cursor,
        )
    except LimitExceededError as exc:
        raise HTTPException(status_code=HTTPStatus.TOO_MANY_REQUESTS,
                            detail="Too Many Requests: rate limit exceeded") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc)) from exc

    accepted = False
    try:
        run = CompatibilityConversationRun(request=agent_request.model_dump(mode="json"))
        response = await stage_authorized_conversation(run, agent_request, actor, northbound=True, created=created)
        if response.status_code != 200:
            return response
        staged = NorthboundPreparedChat(
            conversation=PreparedConversationIngress.model_validate_json(response.body), reservation_key=key,
        )
        accepted = True
        return JSONResponse(staged.model_dump(mode="json"), headers={"Cache-Control": "no-store"})
    finally:
        if key and (not accepted or not runtime_state_service.enabled):
            asyncio.create_task(northbound._release_idempotency_after_delay(key))


@router.post(ManagementOperation.NORTHBOUND_CHAT_RATE.value, include_in_schema=False)
async def authorize_northbound_replay(request: Request):
    _, actor = await read_agentos_callback(request, ManagementOperation.NORTHBOUND_CHAT_RATE, RunSpecModel)
    try:
        await northbound.check_and_consume_rate_limit(actor.tenant_id)
    except LimitExceededError as exc:
        raise HTTPException(status_code=HTTPStatus.TOO_MANY_REQUESTS,
                            detail="Too Many Requests: rate limit exceeded") from exc
    return {}


@router.post(ManagementOperation.NORTHBOUND_CHAT_AUDIT.value, include_in_schema=False)
async def record_northbound_chat(request: Request):
    payload, actor = await read_agentos_callback(
        request, ManagementOperation.NORTHBOUND_CHAT_AUDIT, NorthboundChatAudit, max_bytes=MAX_REQUEST_BYTES,
    )
    if payload.reservation_key:
        asyncio.create_task(northbound._release_idempotency_after_delay(payload.reservation_key))
    if payload.accepted and payload.token_id and payload.token_id > 0:
        try:
            log_token_usage(
                token_id=payload.token_id, call_function_name=payload.operation, related_id=payload.conversation_id,
                created_by=actor.user_id, metadata=payload.metadata,
            )
        except Exception as exc:  # noqa: BLE001 - accounting must not interrupt a run or cancellation
            logger.warning("Northbound chat accounting unavailable: %s", type(exc).__name__)
    return {}


@router.post(ManagementOperation.LOOKUP_NORTHBOUND_STOP.value, include_in_schema=False)
async def lookup_northbound_stop(request: Request) -> AgentActiveRun:
    payload, actor = await read_agentos_callback(request, ManagementOperation.LOOKUP_NORTHBOUND_STOP, CompatibilityStop)
    pending = await prepared_turn.find_pending_turn(payload.conversation_id, actor.user_id, actor.tenant_id)
    return AgentActiveRun(run_id=pending.reference.run_id if pending is not None else None)


@router.post(ManagementOperation.RECONCILE_NORTHBOUND_STOP.value, include_in_schema=False)
async def reconcile_northbound_stop(request: Request) -> AgentActiveRun:
    reference, actor = await read_agentos_callback(
        request, ManagementOperation.RECONCILE_NORTHBOUND_STOP, AgentRunReference,
    )
    scope = (reference.conversation_id, actor.user_id, actor.tenant_id)
    pending = await prepared_turn.find_pending_turn(*scope)
    if pending is not None and pending.reference == reference:
        await prepared_turn.reconcile_turn(pending, _agentos_client())
        pending = await prepared_turn.find_pending_turn(*scope)
    return AgentActiveRun(run_id=pending.reference.run_id if pending is not None else None)
