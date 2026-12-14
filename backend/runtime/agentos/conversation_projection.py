# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Persist and recover public conversation projections in Runtime."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from contracts.agentos import AgentRunLookup, AgentRunReference, AgentStop
from contracts.constants import environment
from contracts.conversation import MessageSource
from contracts.errors.exceptions import RuntimeServiceUnavailableError, RuntimeUpstreamError
from infrastructure.agent_output.prepared_projection import read_assistant_projection
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb import conversation_admission_state as store
from infrastructure.rdb.agent_admission import AdmissionScopeError
from infrastructure.rdb.conversation_projection import get_prepared_projection_receipt, persist_prepared_assistant_projection
from infrastructure.rdb.conversation_turn_metrics import finalize_turn_metrics, read_turn_metrics
from nexent.core.concurrency import run_blocking
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadQueueTimedOut
from runtime.agentos.conversation_confirmation import confirm_conversation
from runtime.agentos.resume import acknowledge_projection, inspect_run, resume_run, stop_run
from runtime.trajectory import notify_projected_reply

logger = logging.getLogger(__name__)
_STAGED_TIMEOUT = timedelta(minutes=1)


async def _io(name, function, *args, **kwargs):
    return await run_blocking(name, function, *args, lane="control-io", owner="runtime", **kwargs)


async def project_conversation(reference: AgentRunReference, actor: ServicePrincipal) -> bool | dict:
    """Finalize a completed journal or leave its staging record for recovery."""
    try:
        turn = await _io("agentos-projection-turn", store.read_prepared_turn, reference, actor.user_id, actor.tenant_id)
        if turn is not None:
            if turn.assistant_message_id is None:
                return False
            metrics = await finish_projection(turn, actor)
            if metrics is not None:
                return {"assistant_message_id": turn.assistant_message_id, "turn_metrics": metrics}
        else:
            saved = await _io("prepared-turn-read-metrics", read_turn_metrics, reference, actor.user_id, actor.tenant_id)
            if saved is not None:
                return saved
    except (AdmissionScopeError, HTTPException, RuntimeServiceUnavailableError, RuntimeUpstreamError,
            SQLAlchemyError, ThreadCapacityExceeded, ThreadQueueTimedOut, ValueError) as exc:
        logger.warning("Deferred terminal conversation projection run_id=%s error=%s", reference.run_id, type(exc).__name__)
        return False
    return True


async def finish_projection(turn: store.PreparedTurn, actor: ServicePrincipal) -> dict | None:
    reference = turn.reference
    scope = {
        "projection_run_id": reference.run_id,
        "conversation_id": reference.conversation_id,
        "message_index": turn.message_index,
        "message_source": turn.message_source,
        "user_id": actor.user_id,
        "tenant_id": actor.tenant_id,
    }
    receipt = await _io("prepared-turn-receipt", get_prepared_projection_receipt, **scope)
    if receipt is not None and receipt[0] != turn.assistant_message_id:
        raise RuntimeServiceUnavailableError("Prepared conversation receipt does not match the reserved message")
    if receipt is None:
        async def read(cursor, user_id, tenant_id):
            return await resume_run(cursor, actor)

        output = await read_assistant_projection(read, reference, actor.user_id, actor.tenant_id)
        projection = output.projection
        await _io(
            "persist-prepared-assistant-projection", persist_prepared_assistant_projection,
            **scope, message_content=output.answer, terminal_status=output.status,
            message_units=projection.units, search_records=projection.search_records,
            image_urls=projection.image_urls, skill_files=output.skill_files,
            automation_proposals=projection.automation_proposals, history_checkpoints=output.checkpoints,
            assistant_message_id=turn.assistant_message_id, memory_agent_id=turn.memory_agent_id,
        )
    try:
        async with asyncio.timeout(2):
            await acknowledge_projection(reference, actor)
    except (TimeoutError, HTTPException, SQLAlchemyError, ThreadCapacityExceeded, ThreadQueueTimedOut) as exc:
        logger.warning("Deferred projection journal cleanup run_id=%s error=%s", reference.run_id, type(exc).__name__)
    metrics = await _io("prepared-turn-metrics", finalize_turn_metrics, turn)
    enabled = await _io("prepared-turn-finished", store.close_turn, turn)
    if (enabled and turn.message_source == MessageSource.CHAT and environment.LOCAL_FILE_MONITORING_ENABLED
            and environment.REDIS_BACKEND_URL and (receipt[1] if receipt else output.status) == "completed"):
        await _io("prepared-turn-notify-reply", notify_projected_reply, turn)
    return metrics


async def reconcile_turn(turn: store.PreparedTurn) -> None:
    reference = turn.reference
    actor = ServicePrincipal(turn.user_id, turn.tenant_id)
    missing = False
    try:
        state = await inspect_run(AgentRunLookup(**reference.model_dump()), actor)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        if datetime.now(timezone.utc) - turn.staged_at < _STAGED_TIMEOUT:
            return
        try:
            state = await stop_run(AgentStop(**reference.model_dump(), prevent_start=True), actor)
        except HTTPException as error:
            if error.status_code != 404:
                raise
            await _io("prepared-turn-gone", store.close_turn, turn, failure_status="failed")
            return
        missing = True
    if (state.run_id, state.conversation_id) != (reference.run_id, reference.conversation_id):
        raise RuntimeServiceUnavailableError("Runtime returned a different conversation run")
    if turn.assistant_message_id is None:
        if state.status == "stopped" and state.latest_event_id is None and (
            missing or (state.cancellation_requested and state.resource_versions is None)
        ):
            await _io("prepared-turn-unstarted", store.close_turn, turn)
            return
        if state.status == "starting" and state.latest_event_id is None:
            return
        try:
            await confirm_conversation(reference, actor)
            turn = await _io("prepared-turn-recovered", store.read_prepared_turn, reference, actor.user_id, actor.tenant_id)
        except AdmissionScopeError:
            await _io("prepared-turn-outside-scope", store.close_turn, turn, failure_status="failed")
            return
        except HTTPException as exc:
            if exc.status_code in {404, 409}:
                return
            raise
        if turn is None:
            return
    if state.status in {"starting", "running"}:
        return
    try:
        await finish_projection(turn, actor)
    except (HTTPException, RuntimeUpstreamError) as exc:
        if exc.status_code not in {404, 410}:
            raise
        failure_status = "stopped" if state.status == "stopped" else "failed"
        await _io("prepared-turn-log-expired", store.close_turn, turn, failure_status=failure_status)


async def recover_pending_turns():
    async def recover(turn):
        try:
            await asyncio.wait_for(reconcile_turn(turn), timeout=30)
        except Exception as exc:
            logger.warning("Deferred conversation recovery run_id=%s error=%s", turn.reference.run_id, type(exc).__name__)

    after_run_id = ""
    while True:
        try:
            turns = await _io("prepared-turn-recovery-list", store.pending_turns, after_run_id, 4)
            after_run_id = turns[-1].reference.run_id if turns else ""
            await asyncio.gather(*(recover(turn) for turn in turns))
        except Exception as exc:
            logger.warning("Unable to read pending conversation turns error=%s", type(exc).__name__)
        await asyncio.sleep(1 if after_run_id else 3)
