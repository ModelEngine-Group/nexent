# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Omit noisy Elasticsearch spans without changing calls or business tracing."""

from types import SimpleNamespace

import pytest
from elastic_transport import (
    ApiResponseMeta,
    HttpHeaders,
    NodeConfig,
    TransportApiResponse,
)
from elasticsearch import _otel
from opentelemetry.context import Context
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from nexent.monitor import monitoring
from nexent.vector_database.elasticsearch_core import ElasticSearchCore


@pytest.fixture
def telemetry(mocker, monkeypatch):
    exporter = InMemorySpanExporter()
    mocker.patch.object(monitoring, "OTLPSpanExporterHTTP", return_value=exporter)
    mocker.patch.object(monitoring.trace, "set_tracer_provider")
    mocker.patch.object(monitoring.metrics, "set_meter_provider")
    manager = object.__new__(monitoring.MonitoringManager)
    manager.__init__()
    manager.configure(monitoring.MonitoringConfig(enable_telemetry=True, export_metrics=False))
    provider = manager._tracer_provider
    monkeypatch.setattr(_otel, "_tracer", provider.get_tracer("elasticsearch-api"))
    yield SimpleNamespace(provider=provider, exporter=exporter, tracer=provider.get_tracer("test"))
    provider.shutdown()
    manager._meter_provider.shutdown()


@pytest.mark.parametrize("fails", [False, True])
def test_ut_sdk_trace_022_alias_lookup_is_not_exported(telemetry, mocker, fails):
    client = ElasticSearchCore("http://elasticsearch.invalid:9200", api_key=None)
    meta = ApiResponseMeta(
        status=200, http_version="1.1", headers=HttpHeaders({"x-elastic-product": "Elasticsearch"}),
        duration=0.01, node=NodeConfig("http", "elasticsearch.invalid", 9200),
    )
    response = TransportApiResponse(meta, {"documents": {}, ".system": {}})
    transport = mocker.patch.object(client.client.transport, "perform_request", side_effect=[
        RuntimeError("unavailable") if fails else response, TransportApiResponse(meta, None),
        TransportApiResponse(meta, {}),
    ])
    try:
        with telemetry.tracer.start_as_current_span("agent.run"):
            assert client.get_user_indices("documents*") == ([] if fails else ["documents"])
            assert client.check_index_exists("documents")
            client.client.indices.refresh(index="documents")
        assert transport.call_count == 3
        assert transport.call_args_list[0].args[:2] == ("GET", "/documents*/_alias")
        assert telemetry.provider.force_flush(timeout_millis=1000)
        spans = {s.name: s for s in telemetry.exporter.get_finished_spans()}
        assert set(spans) == {"agent.run", "indices.refresh"}
        assert spans["indices.refresh"].parent.span_id == spans["agent.run"].context.span_id
    finally:
        client.client.close()
