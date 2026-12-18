# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Log elapsed time for a knowledge catalog request across service boundaries."""

from contextlib import contextmanager
from time import monotonic


@contextmanager
def listing_timing(logger, context, phase, *, enabled=True, **fields):
    if not enabled:
        yield fields
        return
    started = monotonic()
    error_type = cause_type = None
    try:
        yield fields
    except BaseException as error:
        error_type = type(error).__name__
        cause = error.__cause__ or error.__context__
        cause_type = type(cause).__name__ if cause is not None else None
        raise
    finally:
        logger.info(
            'knowledge_listing_timing listing_id=%s operation_id=%s phase=%s elapsed_ms=%.1f error_type=%s cause_type=%s %s',
            context.trace_id or context.operation_id, context.operation_id, phase, (monotonic() - started) * 1000,
            error_type or '-', cause_type or '-', ' '.join(f'{key}={value}' for key, value in fields.items()),
        )
