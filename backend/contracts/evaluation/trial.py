# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Signed handoffs for evaluating one sample without creating a persistent run."""

from pydantic import StrictBool

from agentos.protocol import EvaluationAgentResult, PreparedEvaluationRun, RunSpecModel
from contracts.evaluation.requests import AgentEvaluationTrialRunRequest


class EvaluationTrialPreparation(AgentEvaluationTrialRunRequest):
    """Internal request compatible with Runtime versions that resolve evaluators remotely."""

    snapshot_only: StrictBool = False


class PreparedEvaluationTrial(RunSpecModel):
    snapshot: PreparedEvaluationRun
    evaluator_ids: list[int]


class EvaluationTrialScore(RunSpecModel):
    trial: AgentEvaluationTrialRunRequest
    result: EvaluationAgentResult
    evaluator_ids: list[int]
