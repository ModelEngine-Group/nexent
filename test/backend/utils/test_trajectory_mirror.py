# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Portable OTLP payload, transport acknowledgments and bounded mirror delivery."""

import asyncio
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import grpc
import pytest
import requests
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)

from nexent.core.concurrency import LanePolicy, ThreadManager
from nexent.monitor.trajectory import trajectory_mirror as mirror


@pytest.fixture
def records():
    return [
        {
            "resourceSpans": [
                {
                    "scopeSpans": [
                        {
                            "spans": [
                                {
                                    "traceId": "01" * 16,
                                    "spanId": "02" * 8,
                                    "parentSpanId": "03" * 8,
                                    "flags": 0,
                                    "startTimeUnixNano": "1850000000000000042",
                                    "endTimeUnixNano": "1850000000000000043",
                                    "attributes": [
                                        {"key": "count", "value": {"intValue": "0"}},
                                        {"key": "empty", "value": {"stringValue": ""}},
                                        {
                                            "key": "enabled",
                                            "value": {"boolValue": False},
                                        },
                                    ],
                                    "status": {"code": 2, "message": "diagnostic"},
                                    "links": [
                                        {"traceId": "04" * 16, "spanId": "05" * 8}
                                    ],
                                    "events": [
                                        {
                                            "name": "delta",
                                            "attributes": [
                                                {
                                                    "key": "data",
                                                    "value": {"bytesValue": "VEs="},
                                                }
                                            ],
                                        }
                                    ],
                                }
                            ]
                        }
                    ]
                }
            ]
        }
    ]


def config(protocol):
    return SimpleNamespace(
        otlp_protocol=protocol,
        get_trace_endpoint=lambda: "http://collector.test:4318/v1/traces",
        otlp_headers={"x-tenant": "synthetic"},
    )


def test_wire_preserves_hex_ids_typed_zeroes_events_links_and_nanos(records):
    batch = ExportTraceServiceRequest.FromString(mirror._encode(records + records))
    assert len(batch.resource_spans) == 2
    span = batch.resource_spans[0].scope_spans[0].spans[0]
    assert (span.trace_id, span.span_id, span.parent_span_id) == (
        b"\x01" * 16,
        b"\x02" * 8,
        b"\x03" * 8,
    )
    assert span.flags == 0 and span.end_time_unix_nano - span.start_time_unix_nano == 1
    assert span.start_time_unix_nano == 1850000000000000042
    assert (span.status.code, span.status.message) == (2, "diagnostic")
    assert (span.links[0].trace_id, span.links[0].span_id) == (
        b"\x04" * 16,
        b"\x05" * 8,
    )
    values = [attr.value for attr in span.attributes]
    assert [v.WhichOneof("value") for v in values] == [
        "int_value",
        "string_value",
        "bool_value",
    ]
    assert (values[0].int_value, values[1].string_value, values[2].bool_value) == (
        0,
        "",
        False,
    )
    assert span.events[0].attributes[0].value.bytes_value == b"TK"
    assert (
        records[0]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["traceId"]
        == "01" * 16
    )


@pytest.mark.parametrize("protocol", ["http", "grpc"])
@pytest.mark.parametrize("rejected", [0, 1])
def test_transport_uses_collector_configuration_and_acknowledgment(
    monkeypatch, records, protocol, rejected
):
    factory = MagicMock()
    monkeypatch.setattr(
        mirror, "GrpcExporter" if protocol == "grpc" else "HttpExporter", factory
    )
    exporter = factory.return_value
    exporter._timeout = 2
    settings = config(protocol)
    exporter._headers = tuple(settings.otlp_headers.items())
    message = ExportTraceServiceResponse()
    message.partial_success.rejected_spans = rejected
    if protocol == "grpc":
        exporter._client.Export.return_value = message
    else:
        response = exporter._export.return_value.__enter__.return_value
        response.status_code = 200
        response.content = message.SerializeToString()
    transport = mirror._Transport(settings)
    payload = mirror._encode(records)
    assert transport.send(payload, Event()) is (rejected == 0)
    factory.assert_called_once_with(
        endpoint=settings.get_trace_endpoint(), headers=settings.otlp_headers
    )
    if protocol == "grpc":
        args, kwargs = exporter._client.Export.call_args
        assert args[0].SerializeToString() == payload
        assert kwargs["metadata"] == exporter._headers and 0 < kwargs["timeout"] <= 2
    else:
        assert exporter._export.call_args.args[0] == payload
        assert exporter._session.max_redirects == 0
    transport.close()
    exporter.shutdown.assert_called_once_with()


@pytest.mark.parametrize(
    "status,rejected,expected",
    [(200, 0, True), (200, 1, False), (307, 0, False)],
    ids=["accepted", "partial-rejection", "redirect"],
)
def test_http_client_preserves_wire_acknowledgment_and_deadline(
    monkeypatch, records, status, rejected, expected
):
    message = ExportTraceServiceResponse()
    message.partial_success.rejected_spans = rejected
    content = Mock(return_value=message.SerializeToString())
    response = SimpleNamespace(status_code=status, content=content, error=None)
    submit = Mock(side_effect=[
        SimpleNamespace(error=requests.Timeout(), status_code=None),
        response,
    ])
    client = SimpleNamespace(_timeout=30, _compress=Mock(return_value=b"compressed"), _submit=submit)
    exporter = SimpleNamespace(_client=client, shutdown=Mock())
    monkeypatch.setattr(mirror, "HttpExporter", lambda **kwargs: exporter)
    stop = Mock(wait=Mock(return_value=False))
    transport = mirror._Transport(config("http"))
    payload = mirror._encode(records)
    try:
        assert transport.send(payload, stop) is expected
        client._compress.assert_called_once_with(payload)
        assert submit.call_count == 2
        first, second = (call.args for call in submit.call_args_list)
        assert first[0] == second[0] == b"compressed"
        assert 0 < second[1] <= first[1] <= 10
        assert content.call_count == int(status == 200)
        stop.wait.assert_called_once()
    finally:
        transport.close()
    exporter.shutdown.assert_called_once_with()


def test_http_exporter_never_forwards_trajectory_to_redirect(monkeypatch, records):
    endpoints = []

    def redirect(adapter, request, **kwargs):
        endpoints.append(request.url)
        response = requests.Response()
        response.status_code = 307
        response.headers["Location"] = "https://other.test/traces"
        response.request = request
        response.url = request.url
        response._content = b""
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", redirect)
    settings = config("http")
    transport = mirror._Transport(settings)
    try:
        assert not transport.send(mirror._encode(records), Event())
        assert endpoints == [settings.get_trace_endpoint()]
    finally:
        transport.close()


def test_http_transient_error_retries_and_rejection_stops(monkeypatch, records):
    exporter = MagicMock()
    exporter._timeout = 5
    monkeypatch.setattr(mirror, "HttpExporter", lambda **kwargs: exporter)

    def response(status):
        result = MagicMock()
        result.__enter__.return_value.status_code = status
        return result

    exporter._export.side_effect = [response(503), response(403)]
    stop = Mock()
    stop.wait.return_value = False
    assert not mirror._Transport(config("http")).send(mirror._encode(records), stop)
    assert exporter._export.call_count == 2
    stop.wait.assert_called_once()


def test_legacy_transport_signatures_and_retryable_grpc_status(monkeypatch, records):
    response = MagicMock()
    response.__enter__.return_value.status_code = 200
    response.__enter__.return_value.content = b""
    http = SimpleNamespace(
        _timeout=3, _session=SimpleNamespace(), _export=lambda data: response
    )
    monkeypatch.setattr(mirror, "HttpExporter", lambda **_: http)
    payload = mirror._encode(records)
    assert mirror._Transport(config("http")).send(payload, Event())
    assert 0 < http._timeout <= 3

    class Unavailable(grpc.RpcError):
        def code(self):
            return grpc.StatusCode.UNAVAILABLE

    call = Mock(side_effect=[Unavailable(), ExportTraceServiceResponse()])
    legacy = SimpleNamespace(
        _timeout=3, _client=SimpleNamespace(Export=call), _headers=()
    )
    monkeypatch.setattr(mirror, "GrpcExporter", lambda **_: legacy)
    assert mirror._Transport(config("grpc")).send(
        payload, Mock(wait=Mock(return_value=False))
    )
    assert call.call_count == 2


@pytest.mark.parametrize(
    "span_flags, link_flags", [(True, False), (False, True), (False, False)]
)
def test_mirror_rejects_old_proto_before_any_records_are_sent(
    monkeypatch, span_flags, link_flags
):
    def descriptor(has_flags):
        return SimpleNamespace(fields_by_name={"flags": object()} if has_flags else {})

    span = SimpleNamespace(
        DESCRIPTOR=descriptor(span_flags),
        Link=SimpleNamespace(DESCRIPTOR=descriptor(link_flags)),
    )
    monkeypatch.setattr(mirror, "Span", span)
    with pytest.raises(
        ValueError, match="requires opentelemetry-proto with span and link flags"
    ):
        mirror.TrajectoryMirror(config("http"), queue_max_bytes=1000)


@pytest.fixture
def manager():
    threads = ThreadManager(
        "test-mirror", {"background-service": LanePolicy("background-service", 1, 0)}
    )
    threads.start()
    yield threads
    assert not asyncio.run(threads.shutdown(timeout=3)).stuck_execution_ids


def test_async_queue_counts_inflight_and_flush_reports_loss(
    monkeypatch, manager, records
):
    entered, release = Event(), Event()

    def send(payload, stopping):
        entered.set()
        return release.wait(3)

    transport = Mock()
    transport.send.side_effect = send
    monkeypatch.setattr(mirror, "_Transport", lambda _: transport)
    worker = mirror.TrajectoryMirror(
        config("http"), queue_max_bytes=len(mirror._encode(records))
    )
    worker.start(manager)
    try:
        assert worker.submit(records)
        assert entered.wait(2)
        assert not worker.submit(records)
        assert not worker.force_flush(0)
        release.set()
        assert not worker.force_flush(2000)
        assert worker.submit(records)
        assert worker.force_flush(2000)
    finally:
        release.set()
        worker.shutdown()
    transport.close.assert_called_once_with()
    assert transport.send.call_count == 2
    assert not worker.submit(records)


def test_malformed_or_failed_batch_does_not_kill_worker(
    monkeypatch, manager, records, caplog
):
    transport = Mock()
    transport.send.side_effect = [ValueError("private-response-marker"), True]
    monkeypatch.setattr(mirror, "_Transport", lambda _: transport)
    worker = mirror.TrajectoryMirror(config("http"), queue_max_bytes=20000)
    worker.start(manager)
    try:
        assert not worker.submit([{"bad": "private-input-marker"}])
        assert worker.submit(records)
        assert not worker.force_flush(2000)
        assert worker.submit(records)
        assert worker.force_flush(2000)
    finally:
        worker.shutdown()
    assert "trajectory.mirror_delivery_failed" in caplog.text
    assert (
        "private-response-marker" not in caplog.text
        and "private-input-marker" not in caplog.text
    )


def test_shutdown_drains_admitted_records_once_and_closes_transport(
    monkeypatch, manager, records
):
    transport = Mock()
    transport.send.return_value = True
    monkeypatch.setattr(mirror, "_Transport", lambda _: transport)
    worker = mirror.TrajectoryMirror(config("http"), queue_max_bytes=20000)
    worker.start(manager)
    assert worker.submit(records) and worker.submit(records)
    worker.shutdown()
    worker.shutdown()
    assert worker.force_flush(0)
    assert transport.send.call_count == 2
    transport.close.assert_called_once_with()


def test_service_admission_failure_closes_transport(monkeypatch):
    transport = Mock()
    monkeypatch.setattr(mirror, "_Transport", lambda _: transport)
    manager = Mock()
    manager.register_service.side_effect = RuntimeError("no capacity")
    worker = mirror.TrajectoryMirror(config("http"), queue_max_bytes=100)
    with pytest.raises(RuntimeError, match="no capacity"):
        worker.start(manager)
    worker.shutdown()
    transport.close.assert_called_once_with()
