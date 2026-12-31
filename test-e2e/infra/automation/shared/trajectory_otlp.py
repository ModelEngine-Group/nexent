# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read portable archives and collect real OTLP HTTP/protobuf on loopback."""

import base64
import io
import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from google.protobuf.json_format import ParseDict
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest


@pytest.fixture
def telemetry_receiver():
    state = SimpleNamespace(status=200, requests=[])

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers['Content-Length']))
            message = ExportTraceServiceRequest()
            message.ParseFromString(body)
            state.requests.append((self.path, message))
            self.send_response(state.status)
            self.send_header('Content-Length', '0')
            self.end_headers()

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, name='capture-telemetry')
    thread.start()
    state.endpoint = f'http://127.0.0.1:{server.server_port}'
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        assert not thread.is_alive()


def archived_requests(client):
    response = client.post("/trajectory/conversations/123/export", headers={"Authorization": "admin"})
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        for entry in archive.namelist():
            if entry.endswith(".otlp.jsonl"):
                for line in archive.read(entry).splitlines():
                    yield json.loads(line)


def portable_protobuf(request):
    # OTLP JSON encodes trace/span IDs as hexadecimal; protobuf JSON uses base64.
    for resource in request["resourceSpans"]:
        for scope in resource["scopeSpans"]:
            for span in scope["spans"]:
                for item in [span, *span.get("links", [])]:
                    for key in ("spanId", "parentSpanId", "traceId"):
                        if key in item:
                            item[key] = base64.b64encode(bytes.fromhex(item[key])).decode("ascii")
    return ParseDict(request, ExportTraceServiceRequest())


def indexed_spans(requests):
    indexed = {}
    for request in requests:
        for resource in request.resource_spans:
            for scope in resource.scope_spans:
                for span in scope.spans:
                    key = (span.trace_id, span.span_id)
                    assert key not in indexed, f"Repeated span: {span.name} {span.span_id.hex()}"
                    indexed[key] = (resource.resource, resource.schema_url, scope.scope, scope.schema_url, span)
    return indexed
