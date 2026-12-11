# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Prepare an evaluation trial from an exact persisted Agent version."""

import logging

from contracts.agentos import PreparedEvaluationRun
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, SnapshotCompilationError, WorkbenchError
from contracts.evaluation import AgentEvaluationTrialRunRequest
from nexent.core.concurrency import run_blocking
from runtime.agentos.persisted_agent_preparation import compile_persisted_snapshot

from infrastructure.agentos_identity import ServicePrincipal

logger = logging.getLogger(__name__)


async def prepare_trial_snapshot(trial: AgentEvaluationTrialRunRequest, actor: ServicePrincipal) -> PreparedEvaluationRun:
    try:
        return await run_blocking(
            "evaluation-trial-snapshot", compile_persisted_snapshot,
            trial.agent_id, trial.agent_version_no, trial.query, actor, require_grant=True,
            lane="control-io", owner="runtime",
        )
    except WorkbenchError as exc:
        # The trial runs for the caller, so an Agent without a grant is forbidden, not invalid.
        raise AppException(ErrorCode.COMMON_FORBIDDEN) from exc
    except SnapshotCompilationError as exc:
        logger.warning(
            "evaluation_trial_snapshot_failed stage=%s category=%s error_type=%s",
            exc.stage, exc.category, exc.error_type,
        )
        raise AppException(ErrorCode.SYSTEM_INTERNAL_ERROR, "Failed to run trial evaluation") from exc
