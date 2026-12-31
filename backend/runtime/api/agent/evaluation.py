# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public evaluation trials open the Agent worker in Runtime."""

from uuid import uuid4

from contracts.constants.constants import MODEL_USE_PERMISSION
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
from agentos.identity import ServicePrincipal
from contracts.access.roles import CUSTOM_ROLE_PATTERN, roles_from_record
from nexent.core.concurrency import run_blocking
from permission.authorization.rbac import has_permission, refresh

router = APIRouter(prefix="/agent-evaluations")


def _can_use_model(roles: tuple[str, ...], tenant_id: str) -> bool:
    # Management publishes role edits in a separate process.
    if any(CUSTOM_ROLE_PATTERN.fullmatch(role) for role in roles):
        refresh()
    return has_permission(roles, MODEL_USE_PERMISSION, tenant_id=tenant_id)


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
    if not await run_blocking(
        "evaluation-trial-permission", _can_use_model, roles_from_record(identity), identity["tenant_id"],
        lane="evaluation", owner="runtime",
    ):
        raise HTTPException(status_code=403, detail="Missing required permission: model:use")
    actor = ServicePrincipal(identity["user_id"], identity["tenant_id"])
    try:
        return await run_until_disconnect(request, _execute_trial(trial, actor))
    except (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError) as exc:
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to run trial evaluation") from exc
