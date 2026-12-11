# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""HTTP contract for Runtime thread pool admission failures."""

from starlette.responses import JSONResponse

from contracts.constants.constants import THREAD_POOL_CAPACITY_FULL, THREAD_POOL_QUEUE_TIMEOUT
from contracts.errors.exceptions import RuntimeCapacityExceededError, RuntimeQueueTimeoutError
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadQueueTimedOut

THREAD_CAPACITY_ERRORS = (ThreadCapacityExceeded, ThreadQueueTimedOut)


def runtime_capacity_code(error: Exception) -> str:
    return THREAD_POOL_QUEUE_TIMEOUT if isinstance(error, ThreadQueueTimedOut) else THREAD_POOL_CAPACITY_FULL


def runtime_capacity_response(error: Exception, *, run_id: str | None = None) -> JSONResponse:
    public_error = (RuntimeQueueTimeoutError(error.timeout_seconds) if isinstance(error, ThreadQueueTimedOut)
                    else RuntimeCapacityExceededError())
    headers = {"Retry-After": str(public_error.retry_after_seconds)}
    if run_id is not None:
        headers["X-AgentOS-Run-ID"] = run_id
    return JSONResponse({
        "code": public_error.code,
        "message": str(public_error),
        "retryable": True,
    }, status_code=429, headers=headers)
