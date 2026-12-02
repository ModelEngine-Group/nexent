# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public evaluation trials open the Agent worker in Runtime."""

from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import JSONResponse, Response

from backend.http.server.agentos_lifecycle import run_until_disconnect
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from contracts.evaluation import AgentEvaluationTrialRunRequest
from contracts.evaluation_trial import EvaluationTrialScore
from gateway.identity.context import trusted_identity
from infrastructure.agentos_identity import ServicePrincipal
from runtime.agentos.conversation_ingress import _management_client
from runtime.agentos.prepared_evaluation import execute_prepared_evaluation

router = APIRouter(prefix="/agent-evaluations")


async def _execute_trial(trial: AgentEvaluationTrialRunRequest, actor: ServicePrincipal):
    manager = _management_client()
    prepared = await manager.prepare_evaluation_trial(trial, actor.user_id, actor.tenant_id)
    run_id = uuid4().hex
    result = await execute_prepared_evaluation(prepared.snapshot, actor, run_id=run_id)
    score = EvaluationTrialScore(trial=trial, result=result, evaluator_ids=prepared.evaluator_ids)
    response = await manager.score_evaluation_trial(score, actor.user_id, actor.tenant_id)
    return JSONResponse({"message": "Success", "data": response}, headers={"X-AgentOS-Run-ID": run_id})


@router.post("/trial-run")
async def trial_run(trial: AgentEvaluationTrialRunRequest, request: Request):
    identity = trusted_identity()
    if identity is None or identity["kind"] != "session":
        raise HTTPException(status_code=401, detail="Unauthorized")
    actor = ServicePrincipal(identity["user_id"], identity["tenant_id"])
    try:
        return await run_until_disconnect(request, _execute_trial(trial, actor))
    except RuntimeUpstreamError as exc:
        if exc.status_code == 401:
            raise HTTPException(status_code=503, detail="Evaluation service is unavailable") from exc
        return Response(content=exc.content, status_code=exc.status_code, media_type="application/json")
    except (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError) as exc:
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to run trial evaluation") from exc
