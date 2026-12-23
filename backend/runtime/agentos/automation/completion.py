# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Finalize manual automation from the local Runtime journal."""

import asyncio
import logging
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from agentos.protocol import AgentRunLookup, AgentRunReference, AgentStop
from agentos.ingress.automation import AutomationManualCompletion
from contracts.conversation.messages import MessageSource
from contracts.errors.exceptions import AutomationNotFoundError
from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from contracts.agent.automation import ProjectedRun
from web.server.prepared_projection import read_assistant_projection
from agentos.identity import ServicePrincipal
from tools.automation.execution import ACTIVE_RUN_STATUSES, finish_prepared_projection, finish_prepared_run_state
from infrastructure.rdb import automation_execution as store
from infrastructure.rdb.conversation_projection import get_prepared_projection_receipt, persist_prepared_assistant_projection
from infrastructure.system_configuration.runtime import get_config_snapshot
from nexent.core.concurrency import ThreadCapacityExceeded, ThreadQueueTimedOut, run_blocking
from runtime.agentos.lifecycle.commands import acknowledge_projection, inspect_run, resume_run, stop_run

logger = logging.getLogger(__name__)


async def _io(name, function, *args, **kwargs):
    return await run_blocking(name, function, *args, lane="control-io", owner="runtime", **kwargs)


async def _project(reference: AgentRunReference, run: dict, actor: ServicePrincipal) -> ProjectedRun:
    scope = {
        "projection_run_id": reference.run_id,
        "conversation_id": reference.conversation_id,
        "message_index": run["projection_message_index"],
        "message_source": MessageSource.AUTOMATION,
        "user_id": actor.user_id,
        "tenant_id": actor.tenant_id,
    }
    receipt = await _io("automation-projection-receipt", get_prepared_projection_receipt, **scope)
    if receipt is None:
        async def read(cursor, user_id, tenant_id):
            return await resume_run(cursor, actor)

        try:
            output = await read_assistant_projection(read, reference, actor.user_id, actor.tenant_id)
        except HTTPException as exc:
            if exc.status_code not in {404, 410}:
                raise
            # Another replica may have persisted and acknowledged the journal.
            receipt = await _io("automation-projection-receipt", get_prepared_projection_receipt, **scope)
            if receipt is None:
                raise
    if receipt is not None:
        projected = ProjectedRun(*receipt, 0)
    else:
        projection = output.projection
        memory_scope = {}
        if run.get("projection_memory_agent_id") is not None:
            memory_scope = {
                "memory_agent_id": run["projection_memory_agent_id"],
                "memory_source_message_id": run["user_message_id"],
            }
        message_id = await _io(
            "persist-automation-projection", persist_prepared_assistant_projection,
            **scope, **memory_scope, message_content=output.answer, terminal_status=output.status,
            message_units=projection.units, search_records=projection.search_records,
            image_urls=projection.image_urls, skill_files=output.skill_files,
            automation_proposals=projection.automation_proposals, history_checkpoints=output.checkpoints,
        )
        projected = ProjectedRun(message_id, output.status, output.chunks)
    try:
        async with asyncio.timeout(2):
            await acknowledge_projection(reference, actor)
    except (TimeoutError, HTTPException, SQLAlchemyError, ThreadCapacityExceeded, ThreadQueueTimedOut):
        logger.warning("Deferred projection journal cleanup run_id=%s", reference.run_id)
    return projected


def _timeout_seconds(task: dict) -> float:
    default_timeout = float(
        get_config_snapshot().get("AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS")
    )
    return max(1.0, float(task.get("timeout_seconds") or default_timeout))


async def _finish_timeout(run: dict, task: dict, timeout: float) -> dict:
    return await _io("automation-timeout", finish_prepared_run_state, run, task, "TIMEOUT", {
        "error_code": "AUTOMATION_RUN_TIMEOUT",
        "error_message": f"Automation run exceeded {timeout} seconds.",
    })


async def complete_manual_run(request: AutomationManualCompletion, actor: ServicePrincipal) -> dict:
    run = await _io("manual-automation-result", store.get_run, request.run_id, actor.tenant_id, actor.user_id)
    reference = request.reference
    if run is None or (run.get("trigger_type"), run.get("runtime_run_id"), run.get("conversation_id")) != (
        "MANUAL", reference.run_id, reference.conversation_id,
    ):
        raise AutomationNotFoundError("Automation run not found.")
    if run.get("projection_message_index") is None:
        return run
    if request.outcome != "project" and run["status"] not in ACTIVE_RUN_STATUSES:
        return run

    task = await _io("manual-automation-task", store.get_task, run["task_id"], actor.tenant_id, actor.user_id)
    if task is None:
        raise AutomationNotFoundError("Automation task not found.")
    if request.outcome == "timeout":
        return await _finish_timeout(run, task, _timeout_seconds(task))
    if request.outcome == "skipped":
        return await _io("automation-skip", finish_prepared_run_state, run, task, "SKIPPED", {
            "error_code": "AUTOMATION_RUN_ALREADY_ACTIVE",
            "error_message": "Conversation already has an active run.",
            "projection_message_index": None,
            "projection_memory_agent_id": None,
        })
    projected = None
    if request.outcome == "project":
        try:
            projected = await _project(reference, run, actor)
        except (HTTPException, RuntimeServiceUnavailableError, RuntimeServiceTimeoutError, RuntimeUpstreamError,
                SQLAlchemyError, ThreadCapacityExceeded, ThreadQueueTimedOut):
            logger.warning("Manual automation projection deferred run_id=%s", run["run_id"])
            return run
    return await _io("automation-finish", finish_prepared_projection, run, task, projected)


async def reconcile_manual_projection(run: dict) -> None:
    actor = ServicePrincipal(run["user_id"], run["tenant_id"])
    task = await _io("manual-automation-task", store.get_task, run["task_id"], actor.tenant_id, actor.user_id)
    if task is None:
        return
    reference = AgentRunReference(run_id=run["runtime_run_id"], conversation_id=run["conversation_id"])
    try:
        state = await inspect_run(AgentRunLookup(**reference.model_dump()), actor)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        state = None

    if state is None or state.status in {"starting", "running"}:
        timeout = _timeout_seconds(task)
        active = run["status"] in ACTIVE_RUN_STATUSES
        if active and (datetime.now(timezone.utc) - datetime.fromisoformat(run["started_at"])).total_seconds() < timeout:
            return
        state = await stop_run(AgentStop(**reference.model_dump(), prevent_start=True), actor)
        if active and state.status not in {"completed", "failed"}:
            run = await _finish_timeout(run, task, timeout)
        if state.status in {"starting", "running"} or run.get("projection_message_index") is None:
            return

    try:
        projected = await _project(reference, run, actor)
    except HTTPException as exc:
        if exc.status_code not in {404, 410}:
            raise
        projected = None
    await _io("automation-finish", finish_prepared_projection, run, task, projected)


async def recover_pending_manual_projections() -> None:
    after_run_id = 0
    while True:
        try:
            pending = await _io("manual-automation-pending", store.list_pending_manual_projections, after_run_id, 4)
        except (SQLAlchemyError, ThreadCapacityExceeded, ThreadQueueTimedOut):
            logger.warning("Unable to read pending manual automation projections")
        else:
            after_run_id = pending[-1]["run_id"] if pending else 0
            for run in pending:
                try:
                    await asyncio.wait_for(reconcile_manual_projection(run), timeout=30)
                except Exception as exc:
                    logger.warning("Deferred automation recovery run_id=%s error=%s", run["run_id"], type(exc).__name__)
        await asyncio.sleep(1 if after_run_id else 3)
