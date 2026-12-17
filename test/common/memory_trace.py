# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Capture real memory span attributes and events without exporting them."""

from types import SimpleNamespace

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from infrastructure.memory import telemetry


@pytest.fixture
def memory_trace(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    manager = telemetry.get_monitoring_manager()
    monkeypatch.setattr(telemetry, "get_monitoring_manager", lambda: SimpleNamespace(
        is_enabled=True,
        tracer=provider.get_tracer("memory-test"),
        build_openinference_attributes=manager.build_openinference_attributes,
    ))
    monkeypatch.setattr(telemetry.environment, "MONITORING_TRACE_CONTENT_MODE", "summary")
    try:
        yield lambda: {span.name: span for span in exporter.get_finished_spans()}
    finally:
        provider.shutdown()
