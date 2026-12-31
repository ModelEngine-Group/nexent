# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Prepare scoped Northbound Chat inside Runtime."""

import asyncio
import json
import logging
from hashlib import sha256
from time import monotonic

from agentos.errors import RuntimeMetadataValidationCode, RuntimeMetadataValidationError
from agentos.identity import ServicePrincipal
from agentos.northbound.chat import NorthboundChatPreparation, NorthboundPreparedChat
from agentos.protocol import MAX_REQUEST_BYTES, CompatibilityConversationRun
from agentos.runtime_metadata import runtime_metadata_hash, validate_runtime_metadata
from anyio import CancelScope
from contracts.agent.requests import AgentRequest
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import (
    AgentNotFoundError,
    AppException,
    LimitExceededError,
)
from fastapi import HTTPException
from nexent.core.concurrency import run_blocking
from runtime.agentos.conversation.preparation import stage_local_conversation
from starlette.responses import Response

from infrastructure.rdb.agent_snapshot_records import read_northbound_agent_version
from infrastructure.rdb.conversation_state import conversation_belongs_to
from infrastructure.redis.run_state import runtime_state_service
from infrastructure.system_configuration.runtime import get_config_snapshot
from web.server.agent_attachments import validate_attachment_references
from web.server.northbound import check_and_consume_rate_limit
from web.server.northbound_attachments import normalize_northbound_attachments

logger = logging.getLogger(__name__)
_LOCAL_RESERVATIONS: dict[str, float] = {}
_RESERVATION_LOCK = asyncio.Lock()
_METADATA_ERRORS = {
    RuntimeMetadataValidationCode.METADATA_TOO_LARGE: ErrorCode.CHAT_METADATA_TOO_LARGE,
    RuntimeMetadataValidationCode.MCP_HEADER_KEY_FORBIDDEN: ErrorCode.CHAT_MCP_HEADER_KEY_FORBIDDEN,
    RuntimeMetadataValidationCode.MCP_HEADER_VALUE_TOO_LARGE: ErrorCode.CHAT_MCP_HEADER_VALUE_TOO_LARGE,
    RuntimeMetadataValidationCode.MCP_HEADER_ROUTE_NOT_FOUND: ErrorCode.CHAT_MCP_HEADER_ROUTE_NOT_FOUND,
}


async def _reserve(key: str) -> None:
    ttl = int(
        get_config_snapshot().get("NORTHBOUND_IDEMPOTENCY_TTL_SECONDS")
    )
    if runtime_state_service.enabled:
        try:
            acquired = await runtime_state_service.acquire_idempotency_async(key, ttl)
        except Exception as exc:
            raise LimitExceededError("Idempotency service is unavailable. Please try again later.") from exc
    else:
        async with _RESERVATION_LOCK:
            now = monotonic()
            for expired in [value for value, until in _LOCAL_RESERVATIONS.items() if until <= now]:
                del _LOCAL_RESERVATIONS[expired]
            acquired = key not in _LOCAL_RESERVATIONS
            if acquired:
                _LOCAL_RESERVATIONS[key] = now + ttl
    if not acquired:
        raise LimitExceededError("Duplicate request is still running, please wait.")


async def release_northbound_reservation(key: str) -> None:
    await asyncio.sleep(3)
    if not runtime_state_service.enabled:
        async with _RESERVATION_LOCK:
            _LOCAL_RESERVATIONS.pop(key, None)
        return
    try:
        await runtime_state_service.release_idempotency_async(key)
    except Exception as exc:  # noqa: BLE001 - the lease has an expiry if cleanup fails
        logger.warning("Northbound idempotency release failed: %s", type(exc).__name__)


def _reservation_key(payload: NorthboundChatPreparation, actor: ServicePrincipal, agent_id: int) -> str:
    chat = payload.chat
    if payload.idempotency_key:
        fields = ("client", payload.idempotency_key)
    else:
        metadata = "inherit" if chat.metadata is None else runtime_metadata_hash(chat.metadata)
        fields = ("chat", chat.conversation_id, agent_id, chat.query, metadata)
    return sha256(json.dumps([actor.tenant_id, actor.user_id, *fields]).encode()).hexdigest()


def _attachments(attachments, actor):
    if not attachments:
        return attachments
    return normalize_northbound_attachments(
        attachments, actor.user_id, actor.tenant_id, validate_urls_access=validate_attachment_references,
    )


async def prepare_northbound_chat(payload: NorthboundChatPreparation, actor: ServicePrincipal) -> NorthboundPreparedChat | Response:
    chat = payload.chat
    if len(payload.model_dump_json().encode()) > MAX_REQUEST_BYTES:
        raise HTTPException(status_code=413, detail={"code": "AGENTOS_REQUEST_TOO_LARGE"})
    if chat.replay_cursor is not None:
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_REQUEST"})
    if chat.metadata is not None:
        try:
            validate_runtime_metadata(chat.metadata)
        except RuntimeMetadataValidationError as exc:
            raise AppException(
                _METADATA_ERRORS.get(exc.code, ErrorCode.CHAT_METADATA_INVALID), details={"reason": exc.code.value},
            ) from exc
    try:
        await check_and_consume_rate_limit(actor.tenant_id)
        if chat.conversation_id is not None:
            if chat.conversation_id <= 0:
                raise ValueError("Conversation ID must be positive")
            owned = await run_blocking(
                "northbound-conversation-owner", conversation_belongs_to, chat.conversation_id,
                user_id=actor.user_id, tenant_id=actor.tenant_id, lane="control-io", owner="runtime",
            )
            if not owned:
                raise PermissionError("Conversation is not accessible to the current identity")
        agent_id, version = await run_blocking(
            "northbound-published-agent", read_northbound_agent_version, chat.agent_name, actor.tenant_id,
            lane="control-io", owner="runtime",
        )
        attachments = await run_blocking(
            "northbound-attachment-descriptors", _attachments, chat.attachments, actor, lane="control-io", owner="runtime",
        ) if chat.attachments is not None else None
        request = AgentRequest(
            conversation_id=chat.conversation_id, agent_id=agent_id, version_no=version, query=chat.query,
            minio_files=attachments, metadata=chat.metadata, tool_params=chat.tool_params, model_id=chat.model_id,
            enable_automation_tool=False, stream_cursor=chat.stream_cursor,
        )
        key = _reservation_key(payload, actor, agent_id)
        # A short reservation cannot distinguish a conflict from a completed retry.
        explicit = bool(payload.idempotency_key)
        if not explicit:
            with CancelScope(shield=True):
                await _reserve(key)
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LimitExceededError as exc:
        raise HTTPException(status_code=429, detail="Too Many Requests: rate limit exceeded") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    accepted = False
    try:
        run = CompatibilityConversationRun(
            request=request.model_dump(mode="json"), invocation="northbound",
            idempotency_key=key if explicit else None,
        )
        staged = await stage_local_conversation(
            run, request, actor, northbound=True, northbound_chat=chat if explicit else None,
        )
        if isinstance(staged, Response):
            return staged
        prepared = NorthboundPreparedChat(conversation=staged, reservation_key=None if explicit else key)
        accepted = True
        return prepared
    finally:
        if not accepted and not explicit:
            asyncio.create_task(release_northbound_reservation(key), name="northbound-release-reservation")
