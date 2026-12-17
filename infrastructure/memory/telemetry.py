# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Export memory operation facts with the existing monitoring provider."""

from contextlib import contextmanager

from nexent.monitor.monitoring import get_monitoring_manager
from opentelemetry.trace import Status, StatusCode


TRACE_DETAIL_LIMIT = 20


@contextmanager
def memory_span(name, **attributes):
    manager = get_monitoring_manager()
    if not manager.is_enabled or manager.tracer is None:
        yield None
        return
    with manager.tracer.start_as_current_span(
        name,
        attributes={"openinference.span.kind": "CHAIN", **attributes},
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            yield span
        except BaseException as exc:
            span.set_attribute("error.type", type(exc).__name__)
            span.set_status(Status(StatusCode.ERROR))
            raise


def memory_facts(span, **facts):
    if span is not None and span.is_recording():
        for key, value in facts.items():
            if value is not None:
                span.set_attribute(f"memory.{key}", value)
