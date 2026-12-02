# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Execute northbound chat admissions, replays and stops inside Runtime."""

import asyncio
import logging

from anyio import CancelScope
from fastapi import HTTPException
from starlette.responses import Response

from contracts.agentos import (
    AgentResume,
    AgentRunReference,
    AgentStop,
    CompatibilityStop,
)
from contracts.errors.exceptions import (
    NorthboundStopInProgressError,
    RuntimeServiceTimeoutError,
    RuntimeServiceUnavailableError,
    RuntimeUpstreamError,
)
from contracts.northbound_chat import NorthboundChatAudit, NorthboundChatPreparation
from infrastructure.agent_output.agentos_events import active_run_error_response
from infrastructure.agent_output.northbound import announce_chat_creation, finish_chat_response
from infrastructure.agentos_identity import ServicePrincipal
from runtime.agentos.conversation_ingress import (
    _management_client,
    open_staged_conversation,
    resume_conversation,
)
from runtime.agentos.resume import find_active, stop_run

logger = logging.getLogger(__name__)
_STOP_WAIT_SECONDS = 5.0
_STOP_POLL_SECONDS = 0.25


async def _record(manager, audit: NorthboundChatAudit, actor: ServicePrincipal):
    try:
        await manager.record_northbound_chat(audit, actor.user_id, actor.tenant_id)
    except (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError) as exc:
        logger.warning("Northbound chat accounting unavailable: %s", type(exc).__name__)


def _active_conflict(error: HTTPException | RuntimeUpstreamError) -> bool:
    if error.status_code != 409:
        return False
    if isinstance(error, HTTPException):
        return error.detail == {"code": "AGENTOS_RUN_ALREADY_ACTIVE"}
    return any(key.lower() == "x-stream-status" and value == "conflict" for key, value in error.headers.items())


async def run_northbound_chat(
    payload: NorthboundChatPreparation, actor: ServicePrincipal, request_id: str, token_id: int | None,
) -> Response:
    manager = _management_client()
    chat = payload.chat
    if chat.replay_cursor is not None:
        if chat.conversation_id is None or chat.conversation_id <= 0:
            raise ValueError("Replay requires an existing conversation ID")
        cursor = AgentResume(
            conversation_id=chat.conversation_id, run_id=chat.replay_cursor.partition(":")[0],
            after_event_id=chat.replay_cursor,
        )
        await manager.authorize_northbound_replay(actor.user_id, actor.tenant_id)
        return finish_chat_response(await resume_conversation(cursor, actor), request_id, cursor.conversation_id)

    try:
        prepared = await manager.prepare_northbound_chat(payload, actor.user_id, actor.tenant_id)
    except (HTTPException, RuntimeUpstreamError) as exc:
        if not _active_conflict(exc):
            raise
        conflict = active_run_error_response("zh")
        if chat.conversation_id is not None:
            return finish_chat_response(conflict, request_id, chat.conversation_id)
        conflict.headers["X-Request-Id"] = request_id
        return conflict
    if isinstance(prepared, Response):
        prepared.headers["X-Request-Id"] = request_id
        return prepared

    conversation_id = prepared.conversation.snapshot.conversation_id
    accepted = False
    try:
        try:
            result = await open_staged_conversation(
                prepared.conversation.model_copy(update={"created": False}) if prepared.conversation.created
                else prepared.conversation,
                actor, manager, include_journal_controls=chat.stream_cursor,
                complete_answer=chat.final_answer_mode == "complete",
            )
        except (HTTPException, RuntimeUpstreamError) as exc:
            if not _active_conflict(exc):
                raise
            result = active_run_error_response("zh")
        if prepared.conversation.created:
            announce_chat_creation(result, conversation_id)
        accepted = result.status_code < 400
        return finish_chat_response(result, request_id, conversation_id)
    finally:
        with CancelScope(shield=True):
            await _record(manager, NorthboundChatAudit(
                operation="run_chat", conversation_id=conversation_id, token_id=token_id, metadata=chat.meta_data,
                accepted=accepted, reservation_key=prepared.reservation_key,
            ), actor)


async def _wait_for_stop(manager, reference: AgentRunReference, actor: ServicePrincipal):
    deadline = asyncio.timeout(_STOP_WAIT_SECONDS)
    try:
        async with deadline:
            while True:
                current = await find_active(CompatibilityStop(conversation_id=reference.conversation_id), actor)
                if current.run_id != reference.run_id:
                    pending = await manager.reconcile_northbound_stop(reference, actor.user_id, actor.tenant_id)
                    if pending.run_id != reference.run_id:
                        return
                await asyncio.sleep(_STOP_POLL_SECONDS)
    except TimeoutError as exc:
        if not deadline.expired():
            raise
        raise NorthboundStopInProgressError() from exc


async def stop_northbound_chat(
    conversation_id: int, actor: ServicePrincipal, request_id: str, token_id: int | None, metadata,
) -> dict:
    manager = _management_client()
    payload = CompatibilityStop(conversation_id=conversation_id)
    pending = await manager.lookup_northbound_stop(payload, actor.user_id, actor.tenant_id)
    run_id = pending.run_id
    if run_id is None:
        run_id = (await find_active(payload, actor)).run_id
    cancelled = False
    if run_id is not None:
        reference = AgentRunReference(conversation_id=conversation_id, run_id=run_id)
        state = await stop_run(AgentStop(**reference.model_dump(), prevent_start=pending.run_id is not None), actor)
        await _wait_for_stop(manager, reference, actor)
        cancelled = state.cancellation_requested
    if token_id and token_id > 0:
        await _record(manager, NorthboundChatAudit(
            operation="stop_chat_stream", conversation_id=conversation_id, token_id=token_id, metadata=metadata,
        ), actor)
    message = (
        f"successfully stopped agent run for user_id {actor.user_id}, run_id {conversation_id}"
        if cancelled else f"no running agent or preprocess tasks found for user_id {actor.user_id}, run_id {conversation_id}"
    )
    return {"message": message, "data": conversation_id, "requestId": request_id}
