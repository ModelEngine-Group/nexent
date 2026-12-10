# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Wire the Runtime archive writer and execution observer with shared persistence."""

import logging
from functools import partial
from typing import Literal

from contracts.constants import environment
from infrastructure.rdb.trajectory.repository import ExecutionRepository
from infrastructure.trace.trajectory_notifications import publish
from infrastructure.trace.trajectory_runtime import create_local_processor
from nexent.core.concurrency import run_blocking
from nexent.monitor import get_agent_monitoring_context, get_monitoring_manager
from nexent.monitor.local_content import local_capture_enabled

logger = logging.getLogger(__name__)

_PREPARATION_CODES = frozenset({
    "model_capacity_not_configured",
    "AGENTOS_ATTACHMENT_FORBIDDEN",
    "AGENTOS_EXTERNAL_AGENT_NOT_FOUND",
    "AGENTOS_EXTERNAL_AGENT_REVISION_MISMATCH",
    "AGENTOS_MODEL_BODY_REVISION_MISMATCH",
    "AGENTOS_RESOURCE_UNSUPPORTED",
    "AGENTOS_SKILL_TOOL_REVISION_MISMATCH",
})


class _PreparationFailure(Exception):
    """A diagnostic safe for OTel exception events and status descriptions."""


async def record_preparation_failure(metadata, timing, stage: Literal["first_turn", "runtime"], code=None) -> None:
    """Record a failed preparation that will never enter the SDK worker."""
    manager = get_monitoring_manager()
    if not local_capture_enabled(manager):
        return
    reason = "First turn preparation failed" if stage == "first_turn" else "Agent runtime preparation failed"
    if isinstance(code, str) and code in _PREPARATION_CODES:
        reason += f" ({code})"

    def record():
        try:
            with manager.start_agent_run(metadata, run_timing=timing) as span:
                if span is not None:
                    span.set_attribute("nexent.business_status", "failed")
                    span.set_attribute("nexent.preparation.failure_reason", reason)
                    raise _PreparationFailure(reason) from None
        except _PreparationFailure:
            # Exiting through the SDK's error path marks both the root and its terminal event.
            pass

    try:
        await run_blocking("trajectory-preparation-failure", record, lane="control-io", owner="runtime")
    except Exception:
        # A full lane or an unavailable archive must not replace the run's failure.
        logger.warning("trajectory.preparation_failure_capture_unavailable")


def configure_runtime_trajectory():
    repository = ExecutionRepository()
    processor = create_local_processor(environment, get_agent_monitoring_context, repository=repository)
    if processor is None:
        return None
    from infrastructure.trace import bootstrap
    from infrastructure.trace.trajectory_execution import execution_observer

    if environment.REDIS_BACKEND_URL:
        processor.store.on_publish = partial(publish, environment.REDIS_BACKEND_URL)
    observer = execution_observer(
        capturing=environment.LOCAL_FILE_MONITORING_ENABLED,
        store=processor.store,
        repository=repository,
    )
    bootstrap.configure_trajectory(processor, observer)
    return processor
