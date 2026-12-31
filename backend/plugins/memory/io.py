# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bound optional memory I/O separately from Agent model work."""

import asyncio
import logging
import time

from contracts.constants.environment import MEMORY_QUERY_TIMEOUT_SECONDS, MEMORY_WRITE_TIMEOUT_SECONDS
from nexent.core.concurrency import get_current_thread_manager, get_default_thread_manager
from nexent.core.concurrency import ManagedTaskSpec
from nexent.monitor.monitoring import get_monitoring_manager

logger = logging.getLogger(__name__)


def memory_deadline() -> float:
    return time.monotonic() + MEMORY_QUERY_TIMEOUT_SECONDS


def memory_write_deadline() -> float:
    return time.monotonic() + MEMORY_WRITE_TIMEOUT_SECONDS


def remaining_time(deadline: float) -> float:
    return max(0.0, deadline - time.monotonic())


async def run_memory_io(name, fn, *args, deadline, lane="memory-read", **kwargs):
    """Limit caller wait, including admission, even when transport cancellation is cooperative."""
    remaining = remaining_time(deadline)
    if remaining <= 0:
        raise TimeoutError

    def checked_call():
        if remaining_time(deadline) <= 0:
            raise TimeoutError
        return fn(*args, **kwargs)

    spec = ManagedTaskSpec(task_name=name, owner="memory")
    async with asyncio.timeout(remaining):
        manager = get_current_thread_manager() or get_default_thread_manager()
        if manager is None:
            raise RuntimeError("Memory requires the process ThreadManager")
        return await manager.run(lane, spec, checked_call)


async def optional_memory_io(name, fn, *args, deadline, **kwargs):
    started_at = time.monotonic()
    try:
        return await run_memory_io(name, fn, *args, deadline=deadline, **kwargs)
    except Exception as exc:
        get_monitoring_manager().add_span_event("memory.operation_degraded", {
            "memory.operation": name, "error.type": type(exc).__name__,
        })
        logger.warning(
            "event=memory_operation_degraded operation=%s error_type=%s elapsed_ms=%d",
            name, type(exc).__name__, int((time.monotonic() - started_at) * 1000),
        )
        return None
