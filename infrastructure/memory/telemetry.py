# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Export memory operation facts with the existing monitoring provider."""

from contextlib import contextmanager

from contracts.constants import environment
from nexent.monitor.local_content import local_content_value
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

TRACE_PAYLOAD_ITEMS = 8
TRACE_TEXT_CHARS = 320


def memory_payload_enabled(span):
    return (span is not None and span.is_recording()
            and environment.MONITORING_TRACE_CONTENT_MODE != "metrics")


def memory_text(text):
    try:
        text = local_content_value(text, redact_json_strings=True)
    except (TypeError, ValueError, RecursionError):
        return "[preview unavailable]"
    if len(text) <= TRACE_TEXT_CHARS:
        return text
    return text[:TRACE_TEXT_CHARS] + "…"


def memory_sample(items, project):
    return {"count": len(items), "sample": [project(item) for item in items[:TRACE_PAYLOAD_ITEMS]],
            "sampled": len(items) > TRACE_PAYLOAD_ITEMS}


def memory_payload(span, *, input_value=None, output_value=None):
    """Write bounded, sanitized OpenInference payloads without affecting memory operations."""
    if not memory_payload_enabled(span):
        return
    try:
        payloads = {
            "input": input_value, "output": output_value,
        }
        manager = get_monitoring_manager()
        for target, value in payloads.items():
            if value is None:
                continue
            safe = local_content_value(value, redact_json_strings=True)
            attributes = manager.build_openinference_attributes("CHAIN", **{f"{target}_value": safe})
            key = f"{target}.value"
            if key in attributes and not attributes.get(f"{target}.truncated"):
                attributes[f"{target}.mime_type"] = "application/json"
            span.set_attributes(attributes)
    except Exception:
        memory_facts(span, payload_unavailable=True)
