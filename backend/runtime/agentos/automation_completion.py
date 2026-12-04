# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Finalize manual automation from the local Runtime journal."""

import asyncio
import logging

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from contracts.agentos import AgentRunReference
from contracts.automation_ingress import AutomationManualCompletion
from contracts.constants.environment import AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS
from contracts.conversation import MessageSource
from contracts.errors.exceptions import AutomationNotFoundError, RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from infrastructure.agent_output.prepared_projection import ProjectedRun, read_assistant_projection
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.automation_execution import ACTIVE_RUN_STATUSES, finish_prepared_projection, finish_prepared_run_state
from infrastructure.rdb import automation_execution as store
from infrastructure.rdb.conversation_projection import get_prepared_projection_receipt, persist_prepared_assistant_projection
from nexent.core.concurrency import ThreadCapacityExceeded, ThreadQueueTimedOut, run_blocking
from runtime.agentos.resume import acknowledge_projection, resume_run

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
    if receipt is not None:
        projected = ProjectedRun(*receipt, 0)
    else:
        async def read(cursor, user_id, tenant_id):
            return await resume_run(cursor, actor)

        output = await read_assistant_projection(read, reference, actor.user_id, actor.tenant_id)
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
        timeout = max(1.0, float(task.get("timeout_seconds") or AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS))
        return await _io("automation-timeout", finish_prepared_run_state, run, task, "TIMEOUT", {
            "error_code": "AUTOMATION_RUN_TIMEOUT",
            "error_message": f"Automation run exceeded {timeout} seconds.",
        })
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
