# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Manage automation state on behalf of the signed Runtime caller."""

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder

from contracts.agentos import AgentStop, ManagementOperation
from contracts.automation_ingress import AutomationCancellationResult, AutomationRunCancellation
from contracts.errors.exceptions import AgentAutomationError
from management.api.agentos_request import read_agentos_callback
from management.api.automation.agent_automation import _map_error, _public_run
from management.services.automation.service import agent_automation_facade
from nexent.core.concurrency import run_blocking

router = APIRouter()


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
