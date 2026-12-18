# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public evaluation trials open the Agent worker in Runtime."""

from uuid import uuid4

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError
from contracts.evaluation.requests import AgentEvaluationTrialRunRequest
from fastapi import APIRouter, HTTPException, Request
from permission.identity.context import trusted_identity
from runtime.agentos.evaluation.trial_preparation import prepare_trial_snapshot
from runtime.agentos.evaluation.trial_scoring import (
    resolve_trial_evaluator_ids,
    score_evaluation_trial,
)
from runtime.agentos.prepared.evaluation import execute_prepared_evaluation
from starlette.responses import JSONResponse

from web.server.agentos_lifecycle import run_until_disconnect
from infrastructure.agentos_identity import ServicePrincipal

router = APIRouter(prefix="/agent-evaluations")


async def _execute_trial(trial: AgentEvaluationTrialRunRequest, actor: ServicePrincipal):
    evaluator_ids = await resolve_trial_evaluator_ids(trial.evaluator_ids, actor)
    snapshot = await prepare_trial_snapshot(trial, actor)
    run_id = uuid4().hex
    result = await execute_prepared_evaluation(snapshot, actor, run_id=run_id)
    response = await score_evaluation_trial(trial, result, evaluator_ids, actor)
    return JSONResponse({"message": "Success", "data": response}, headers={"X-AgentOS-Run-ID": run_id})


@router.post("/trial-run")
async def trial_run(trial: AgentEvaluationTrialRunRequest, request: Request):
    identity = trusted_identity()
    if identity is None or identity["kind"] != "session":
        raise HTTPException(status_code=401, detail="Unauthorized")
    actor = ServicePrincipal(identity["user_id"], identity["tenant_id"])
    try:
        return await run_until_disconnect(request, _execute_trial(trial, actor))
    except (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError) as exc:
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to run trial evaluation") from exc
