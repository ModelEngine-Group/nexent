# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Manage automation state on behalf of the signed Runtime caller."""

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder

from contracts.agentos import AgentStop, ManagementOperation
from contracts.automation_ingress import (
    AutomationCancellationResult,
    AutomationManualAdmission,
    AutomationManualCompletion,
    AutomationManualPreparation,
    AutomationRunCancellation,
)
from contracts.errors.exceptions import AgentAutomationError, AutomationCapabilityBindingInvalidError, AutomationNotFoundError
from infrastructure.automation_execution import automation_task_revision
from infrastructure.rdb.automation_execution import get_run
from management.api.system.agentos_request import read_agentos_callback
from management.api.automation.agent_automation import _map_error, _public_run
from management.services.automation.runner import agent_automation_runner
from management.services.automation.service import agent_automation_facade
from nexent.core.concurrency import run_blocking

router = APIRouter()


@router.post(ManagementOperation.PREPARE_AUTOMATION_RUN.value, include_in_schema=False)
async def prepare_automation_run(request: Request) -> AutomationManualAdmission:
    payload, actor = await read_agentos_callback(
        request, ManagementOperation.PREPARE_AUTOMATION_RUN, AutomationManualPreparation,
    )
    try:
        task = await run_blocking(
            "manual-automation-task", agent_automation_facade._get_owned_task,
            payload.task_id, actor.tenant_id, actor.user_id, lane="control-io", owner="management",
        )
        if payload.run_id is None:
            run, snapshot, remaining = await agent_automation_runner.prepare_manual_run(task)
        else:
            admitted = await run_blocking(
                "manual-automation-run-binding", get_run, payload.run_id, actor.tenant_id, actor.user_id,
                lane="control-io", owner="management",
            )
            if admitted is None or (admitted["trigger_type"], admitted["task_id"], admitted["conversation_id"]) != (
                "MANUAL", task["task_id"], task["conversation_id"],
            ):
                raise AutomationNotFoundError("Automation run not found.")
            if payload.source is not None and (
                admitted.get("user_message_id") != payload.source.message_id
                or automation_task_revision(task) != payload.source.task_revision
            ):
                raise AutomationCapabilityBindingInvalidError("Automation preparation has changed.")
            options = {"source": payload.source} if payload.source is not None else {}
            run, snapshot, remaining = await agent_automation_runner.prepare_admitted_manual_run(task, admitted, **options)
    except AgentAutomationError as exc:
        raise _map_error(exc) from exc
    return AutomationManualAdmission(
        run=jsonable_encoder(_public_run(run)), snapshot=snapshot, remaining_seconds=remaining,
    )


@router.post(ManagementOperation.COMPLETE_AUTOMATION_RUN.value, include_in_schema=False)
async def complete_automation_run(request: Request) -> dict:
    payload, actor = await read_agentos_callback(
        request, ManagementOperation.COMPLETE_AUTOMATION_RUN, AutomationManualCompletion,
    )
    try:
        result = await agent_automation_runner.complete_manual_run(payload, actor.user_id, actor.tenant_id)
    except AgentAutomationError as exc:
        raise _map_error(exc) from exc
    return jsonable_encoder(_public_run(result))


@router.post(ManagementOperation.CANCEL_AUTOMATION_RUN.value, include_in_schema=False)
async def cancel_automation_run(request: Request) -> AutomationCancellationResult:
    payload, actor = await read_agentos_callback(
        request, ManagementOperation.CANCEL_AUTOMATION_RUN, AutomationRunCancellation,
    )
    try:
        run, target = await run_blocking(
            "automation-cancel", agent_automation_facade.prepare_run_cancellation,
            payload.run_id, actor.tenant_id, actor.user_id, lane="control-io", owner="management",
        )
    except AgentAutomationError as exc:
        raise _map_error(exc) from exc
    stop = None
    if target is not None and target.get("runtime_run_id"):
        stop = AgentStop(
            run_id=target["runtime_run_id"], conversation_id=target["conversation_id"], prevent_start=True,
        )
    return AutomationCancellationResult(run=jsonable_encoder(_public_run(run)), stop=stop)
