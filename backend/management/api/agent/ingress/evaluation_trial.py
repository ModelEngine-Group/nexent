# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Prepare evaluation snapshots and score Runtime observations under a signed actor."""

from fastapi import APIRouter, HTTPException, Request

from agentos.protocol import MAX_REQUEST_BYTES, EvaluationAgentRun, ManagementOperation
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, WorkbenchError
from contracts.evaluation.trial import EvaluationTrialPreparation, EvaluationTrialScore, PreparedEvaluationTrial
from management.api.system.agentos_request import read_agentos_callback
from management.services.agent.preparation.evaluation_snapshot import prepare_evaluation_snapshot
from management.services.evaluation.runs import load_trial_evaluators, run_evaluation_trial_in_worker
from nexent.core.concurrency import run_blocking

router = APIRouter()


@router.post(ManagementOperation.PREPARE_EVALUATION_TRIAL.value, include_in_schema=False)
async def prepare_trial(request: Request) -> PreparedEvaluationTrial:
    trial, actor = await read_agentos_callback(
        request, ManagementOperation.PREPARE_EVALUATION_TRIAL, EvaluationTrialPreparation, max_bytes=MAX_REQUEST_BYTES,
    )
    evaluators = []
    if not trial.snapshot_only:
        loaded = await run_blocking(
            "evaluation-trial-evaluators", load_trial_evaluators, trial.evaluator_ids, actor.tenant_id,
            lane="evaluation", owner="management",
        )
        evaluators = list(loaded)
    agent = EvaluationAgentRun(agent_id=trial.agent_id, version_no=trial.agent_version_no, query=trial.query)
    try:
        snapshot = await prepare_evaluation_snapshot(agent, actor.user_id, actor.tenant_id)
    except WorkbenchError as exc:
        # Keep the run boundary's own status, for example 403 for an Agent without a grant.
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code}) from exc
    if snapshot is None:
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to run trial evaluation")
    return PreparedEvaluationTrial(snapshot=snapshot, evaluator_ids=evaluators)


@router.post(ManagementOperation.SCORE_EVALUATION_TRIAL.value, include_in_schema=False)
async def score_trial(request: Request) -> dict:
    payload, actor = await read_agentos_callback(
        request, ManagementOperation.SCORE_EVALUATION_TRIAL, EvaluationTrialScore, max_bytes=MAX_REQUEST_BYTES,
    )
    trial = payload.trial
    return await run_blocking(
        "agent-evaluation-trial-score", run_evaluation_trial_in_worker,
        lane="evaluation", owner="management",
        tenant_id=actor.tenant_id, user_id=actor.user_id, agent_id=trial.agent_id,
        agent_version_no=trial.agent_version_no, query=trial.query, judge_model_id=trial.judge_model_id,
        language=trial.language, agent_result=payload.result, evaluator_ids=payload.evaluator_ids,
    )
