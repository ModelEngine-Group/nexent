# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Wire the Runtime archive writer and execution observer with shared persistence."""

import logging
from functools import partial
from typing import Literal

from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from contracts.constants import environment
from infrastructure.rdb.trajectory.repository import ExecutionRepository
from infrastructure.trace.trajectory_notifications import publish
from infrastructure.trace.trajectory_runtime import create_local_processor
from infrastructure.trace.trajectory_store import CaptureIdentity
from nexent.consts.mcp_errors import iter_leaf_exceptions
from nexent.core.concurrency import run_blocking
from nexent.core.models.capacity_budget import InvalidReservePolicy, NoSafeInputCapacity
from nexent.core.models.capacity_resolver import InvalidCapacityConfiguration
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


_CAPACITY_DETAILS = {
    "small_window": (
        "模型的上下文窗口过小，至少需要 2 个 Token。请按模型实际支持的输入和输出总长度设置上下文窗口。",
        "The context window is too small. Set it to the model's combined input and output limit (at least 2 tokens).",
    ),
    "missing_window": (
        "未配置模型的上下文窗口。请填写模型支持的输入和输出总长度。",
        "The context window is missing. Configure the model's combined input and output limit.",
    ),
    "legacy_budget": (
        "当前上下文预算使用了旧版配置。请按最新的模型容量配置重新生成预算。",
        "The context budget is outdated. Rebuild it using the current model capacity settings.",
    ),
    "NoSafeInputCapacity": (
        "无法确定模型可用的输入容量。请检查模型的上下文窗口和上下文预算配置。",
        "Unable to determine the available input capacity. Check the model's context window and budget settings.",
    ),
    "InvalidCapacityConfiguration": (
        "模型容量配置无效。请检查上下文窗口和最大输出长度，最大输出长度不能超过上下文窗口。",
        "Invalid model capacity settings. Check that the maximum output length does not exceed the context window.",
    ),
    "InvalidReservePolicy": (
        "上下文预留策略无效。请检查上下文剩余空间的预留比例。",
        "Invalid context reserve policy. Check the ratio of space reserved in the context window.",
    ),
}


def _preparation_reason(stage, code, failure, language):
    """Keep the diagnostic independent of the public chat receipt and exception text."""
    first = stage == "first_turn"
    title = "First turn preparation failed" if first else "Agent runtime preparation failed"
    if failure is not None:
        for cause in iter_leaf_exceptions(failure):
            if type(cause) not in (NoSafeInputCapacity, InvalidCapacityConfiguration, InvalidReservePolicy):
                continue
            name = type(cause).__name__
            key = cause.reason if isinstance(cause, NoSafeInputCapacity) else None
            zh, en = _CAPACITY_DETAILS.get(key, _CAPACITY_DETAILS[name])
            if language == "zh":
                title = "首轮准备失败" if first else "智能体运行准备失败"
                return f"{title}（{name}）\n{zh}"
            return f"{title} ({name})\n{en}"
    if isinstance(code, str) and code in _PREPARATION_CODES:
        return f"{title} ({code})"
    return title


class _PreparationFailure(Exception):
    """A diagnostic safe for OTel exception events and status descriptions."""


async def record_preparation_failure(
    metadata, timing, stage: Literal["first_turn", "runtime"], code=None, *, failure=None,
) -> None:
    """Record a failed preparation that will never enter the SDK worker."""
    manager = get_monitoring_manager()
    if not local_capture_enabled(manager):
        return

    def record():
        try:
            reason = _preparation_reason(stage, code, failure, metadata.language)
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


def notify_projected_reply(turn):
    """The archive notification may have arrived while the assistant was still streaming."""
    reference = turn.reference
    try:
        row = ExecutionRepository.latest_for_run(reference.conversation_id, turn.user_id, reference.run_id)
        if row:
            identity = CaptureIdentity(turn.tenant_id, turn.user_id, str(reference.conversation_id),
                                       str(row.agent_id) if row.agent_id is not None else None)
            publish(environment.REDIS_BACKEND_URL, identity, row.trajectory_id)
    except (RedisError, SQLAlchemyError, ValueError) as exc:
        logger.warning("Projected reply notification unavailable exception_type=%s", type(exc).__name__)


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
