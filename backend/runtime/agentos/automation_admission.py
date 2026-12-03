# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Admit manual automation runs with Runtime's execution state and database."""

import asyncio

from anyio import CancelScope
from contracts.agentos import AgentRunReference, CompatibilityStop
from contracts.automation_ingress import (
    AutomationManualAdmission,
    AutomationManualPreparation,
)
from contracts.errors.exceptions import (
    AutomationNotFoundError,
    RuntimeServiceTimeoutError,
    RuntimeServiceUnavailableError,
    RuntimeUpstreamError,
)
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from nexent.core.concurrency import (
    ThreadCapacityExceeded,
    ThreadQueueTimedOut,
    run_blocking,
)
from runtime.agentos.resume import find_active

from backend.http.server.automation import public_automation_run
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.automation_execution import finish_legacy_run
from infrastructure.rdb import automation_execution as store


async def prepare_manual_admission(task_id: int, actor: ServicePrincipal, prepare_snapshot) -> AutomationManualAdmission:
    task = await run_blocking(
        "manual-automation-task", store.get_task, task_id, actor.tenant_id, actor.user_id,
        lane="control-io", owner="runtime",
    )
    if task is None:
        raise AutomationNotFoundError("Automation task not found.")

    conversation_busy = inspection_failed = False
    try:
        active = await find_active(CompatibilityStop(conversation_id=task["conversation_id"]), actor)
        conversation_busy = active.run_id is not None
    except (HTTPException, ThreadCapacityExceeded, ThreadQueueTimedOut):
        inspection_failed = True

    with CancelScope(shield=True):
        task, run = await run_blocking(
            "manual-automation-admission", store.create_manual_run, task,
            conversation_busy=conversation_busy, inspection_failed=inspection_failed,
            lane="control-io", owner="runtime",
        )
    if run["status"] != "RUNNING":
        return AutomationManualAdmission(run=jsonable_encoder(public_automation_run(run)))

    try:
        prepared = await prepare_snapshot(AutomationManualPreparation(task_id=task_id, run_id=run["run_id"]), actor)
        reference = AgentRunReference(run_id=run["runtime_run_id"], conversation_id=run["conversation_id"])
        identity = (run["run_id"], reference.run_id, reference.conversation_id)
        if (
            (prepared.run.get("run_id"), prepared.run.get("runtime_run_id"), prepared.run.get("conversation_id"))
            != identity
            or (prepared.snapshot is not None and (
                prepared.snapshot.run_id, prepared.snapshot.conversation_id,
            ) != (reference.run_id, reference.conversation_id))
        ):
            raise RuntimeServiceUnavailableError("Automation snapshot does not match the admitted run")
        return prepared
    except (asyncio.CancelledError, RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError):
        with CancelScope(shield=True):
            await run_blocking(
                "manual-automation-preparation-failed", finish_legacy_run, run, task, "FAILED", {
                    "error_code": "AUTOMATION_RUN_FAILED",
                    "error_message": "Automation resources could not be prepared.",
                },
                lane="control-io", owner="runtime",
            )
        raise
