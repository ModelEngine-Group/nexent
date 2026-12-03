# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public automation execution controls owned by Runtime."""

import asyncio
import logging

from anyio import CancelScope
from contracts.agentos import AgentRunReference, AgentStop
from contracts.automation import AutomationResponse
from contracts.automation_ingress import (
    AutomationManualCompletion,
    AutomationManualPreparation,
)
from contracts.errors.exceptions import (
    AgentAutomationError,
    RuntimeServiceTimeoutError,
    RuntimeServiceUnavailableError,
    RuntimeUpstreamError,
)
from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from gateway.identity.context import trusted_identity
from nexent.core.concurrency import (
    ThreadCapacityExceeded,
    ThreadQueueTimedOut,
    run_blocking,
)
from runtime.agentos.automation_admission import prepare_manual_admission
from runtime.agentos.automation_completion import complete_manual_run
from runtime.agentos.conversation_ingress import _management_client
from runtime.agentos.prepared_run import start_prepared_run
from runtime.agentos.resume import stop_run
from runtime.executions import AgentRunConcurrencyExceededError
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import Response

from backend.http.server.automation import automation_http_error, public_automation_run
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.automation_execution import prepare_run_cancellation

router = APIRouter(prefix="/agent/automations")
logger = logging.getLogger(__name__)


def _session_actor() -> ServicePrincipal:
    identity = trusted_identity()
    if identity is None or identity["kind"] != "session":
        raise HTTPException(status_code=401, detail="Unauthorized")
    return ServicePrincipal(identity["user_id"], identity["tenant_id"])


def _public_result(run, response: Response) -> AutomationResponse:
    if isinstance(execution_id := run.get("runtime_run_id"), str):
        response.headers["X-AgentOS-Run-ID"] = execution_id
    return AutomationResponse(data=run)


def _upstream_error(exc: RuntimeUpstreamError) -> Response:
    if exc.status_code == 401:
        raise HTTPException(status_code=503, detail="Automation service is unavailable") from exc
    return Response(content=exc.content, status_code=exc.status_code, headers=exc.headers)


async def _stop_local(reference: AgentStop, actor: ServicePrincipal) -> None:
    try:
        await asyncio.wait_for(stop_run(reference, actor), timeout=3)
    except (HTTPException, TimeoutError):
        logger.warning("Unable to stop automation run_id=%s", reference.run_id)


async def _run_manual_task(prepared, actor):
    snapshot = prepared.snapshot
    if snapshot is None:
        return prepared.run
    reference = AgentRunReference(run_id=snapshot.run_id, conversation_id=snapshot.conversation_id)

    async def complete(outcome):
        payload = AutomationManualCompletion(run_id=prepared.run["run_id"], reference=reference, outcome=outcome)
        return await complete_manual_run(payload, actor)

    deadline = asyncio.timeout(prepared.remaining_seconds)
    try:
        async with deadline:
            outcome = "project"
            try:
                admitted = await start_prepared_run(snapshot, actor)
                if admitted != reference:
                    return prepared.run
            except (AgentRunConcurrencyExceededError, ThreadCapacityExceeded, ThreadQueueTimedOut):
                outcome = "rejected"
            except HTTPException as exc:
                if exc.status_code == 409 and exc.detail == {"code": "AGENTOS_RUN_ALREADY_ACTIVE"}:
                    outcome = "skipped"
                elif exc.status_code in {400, 401, 403, 404, 409, 413, 422}:
                    outcome = "rejected"
                else:
                    return prepared.run
            return await complete(outcome)
    except TimeoutError:
        if not deadline.expired():
            raise
        await _stop_local(AgentStop(**reference.model_dump(), prevent_start=True), actor)
        return await complete("timeout")


async def _compile_manual_snapshot(payload: AutomationManualPreparation, actor: ServicePrincipal):
    return await _management_client().prepare_automation_run(payload, actor.user_id, actor.tenant_id)


@router.post("/{task_id}/run", response_model=AutomationResponse)
async def run_automation_task(task_id: int, response: Response):
    actor = _session_actor()
    try:
        prepared = await prepare_manual_admission(task_id, actor, _compile_manual_snapshot)
        run = await _run_manual_task(prepared, actor)
        return _public_result(jsonable_encoder(public_automation_run(run)), response)
    except AgentAutomationError as exc:
        raise automation_http_error(exc) from exc
    except RuntimeUpstreamError as exc:
        return _upstream_error(exc)
    except (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, SQLAlchemyError,
            ThreadCapacityExceeded, ThreadQueueTimedOut) as exc:
        raise HTTPException(status_code=503, detail="Automation service is unavailable") from exc


@router.post("/runs/{run_id}/cancel", response_model=AutomationResponse)
async def cancel_automation_run(run_id: int, response: Response):
    actor = _session_actor()
    try:
        with CancelScope(shield=True):
            run, target = await run_blocking(
                "automation-cancel", prepare_run_cancellation,
                run_id, actor.tenant_id, actor.user_id, lane="control-io", owner="runtime",
            )
            if target is not None and target.get("runtime_run_id"):
                reference = AgentStop(
                    run_id=target["runtime_run_id"], conversation_id=target["conversation_id"], prevent_start=True,
                )
                await _stop_local(reference, actor)
        return _public_result(jsonable_encoder(public_automation_run(run)), response)
    except AgentAutomationError as exc:
        raise automation_http_error(exc) from exc
