# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve old and prepared conversation runs without leaving Runtime."""

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from contracts.agentos import (
    AgentMessageRunLookup,
    AgentResume,
    AgentRunLookup,
    CompatibilityStop,
    CursorlessConversationResume,
)
from contracts.errors.exceptions import RuntimeServiceUnavailableError, WorkbenchError
from infrastructure.rdb import conversation_admission_state as store
from infrastructure.rdb.agent_admission import AdmissionScopeError
from nexent.core.concurrency import run_blocking
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadQueueTimedOut
from runtime.agentos.resume import find_active, inspect_run


async def _read(task, function, *args):
    try:
        return await run_blocking(task, function, *args, lane="control-io", owner="runtime")
    except AdmissionScopeError as exc:
        raise HTTPException(status_code=403, detail="Conversation is not accessible to the current identity") from exc
    except WorkbenchError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code}) from exc
    except (SQLAlchemyError, ThreadCapacityExceeded, ThreadQueueTimedOut) as exc:
        raise RuntimeServiceUnavailableError("Conversation resume state is unavailable") from exc


async def _inspect_legacy(conversation_id, message, actor):
    by_run = isinstance(message, store.LegacyResumeReceipt)
    lookup = (
        AgentRunLookup(conversation_id=conversation_id, run_id=message.run_id) if by_run else
        AgentMessageRunLookup(conversation_id=conversation_id, assistant_message_id=message.assistant_message_id)
    )
    try:
        state = await inspect_run(lookup, actor)
    except HTTPException as exc:
        if exc.status_code in ({404, 503} if by_run else {404, 422, 503}):
            return None
        raise
    if by_run and (state.conversation_id, state.run_id) != (conversation_id, message.run_id):
        raise RuntimeServiceUnavailableError("Resolved a different legacy conversation run")
    if (state.conversation_id, state.assistant_message_id, state.status) == (
        conversation_id, message.assistant_message_id, message.status,
    ):
        return message.status
    return None


async def _active_legacy_plan(conversation_id, actor):
    try:
        active = await find_active(CompatibilityStop(conversation_id=conversation_id), actor)
        if active.run_id is None:
            return CursorlessConversationResume(kind="fallback")
        state = await inspect_run(AgentRunLookup(conversation_id=conversation_id, run_id=active.run_id), actor)
    except HTTPException as exc:
        if exc.status_code in {404, 503}:
            return CursorlessConversationResume(kind="fallback")
        raise
    if (state.conversation_id, state.run_id) != (conversation_id, active.run_id):
        raise RuntimeServiceUnavailableError("Resolved a different active conversation run")
    if state.assistant_message_id is None:
        return CursorlessConversationResume(kind="fallback")
    last_unit = await _read(
        "legacy-run-resume-index", store.read_legacy_resume_index,
        conversation_id, state.assistant_message_id, actor.user_id, actor.tenant_id,
    )
    if last_unit is None:
        return CursorlessConversationResume(kind="fallback")
    return CursorlessConversationResume(
        kind="legacy", cursor=AgentResume(conversation_id=conversation_id, run_id=active.run_id), last_unit=last_unit,
    )


async def resolve_cursorless_plan(conversation_id, actor) -> CursorlessConversationResume:
    current = await _read(
        "prepared-turn-cursorless-resume", store.read_cursorless_resume,
        conversation_id, actor.user_id, actor.tenant_id,
    )
    if isinstance(current, (store.LegacyResumeReceipt, store.LegacyTerminalMessage)):
        current = await _inspect_legacy(conversation_id, current, actor)
    if current == store.NO_ASSISTANT_MESSAGE:
        return CursorlessConversationResume(kind="empty")
    if isinstance(current, str):
        return CursorlessConversationResume(kind="settled", status=current)
    if current is None:
        return await _active_legacy_plan(conversation_id, actor)
    if current.assistant_message_id is None:
        return CursorlessConversationResume(kind="pending")
    return CursorlessConversationResume(kind="prepared", cursor=AgentResume(**current.reference.model_dump()))
