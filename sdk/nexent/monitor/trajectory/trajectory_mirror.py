# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Send confirmed portable trajectory records to the configured OTLP receiver."""

import base64
import logging
import time
from collections import deque
from threading import Condition, Event

import grpc
import requests
from google.protobuf.json_format import ParseDict, ParseError
from opentelemetry import context
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
    OTLPSpanExporter as GrpcExporter,
)
from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
    OTLPSpanExporter as HttpExporter,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)
from opentelemetry.proto.trace.v1.trace_pb2 import Span

from nexent.core.concurrency import ManagedThreadSpec

logger = logging.getLogger(__name__)
_ID_FIELDS = {"traceId", "spanId", "parentSpanId"}
_GRPC_RETRYABLE = frozenset(
    {
        grpc.StatusCode.ABORTED,
        grpc.StatusCode.CANCELLED,
        grpc.StatusCode.DATA_LOSS,
        grpc.StatusCode.DEADLINE_EXCEEDED,
        grpc.StatusCode.OUT_OF_RANGE,
        grpc.StatusCode.RESOURCE_EXHAUSTED,
        grpc.StatusCode.UNAVAILABLE,
    }
)


def _protobuf_json(value):
    # OTLP JSON represents IDs in hex; protobuf JSON expects base64 for bytes.
    if isinstance(value, dict):
        return {
            key: base64.b64encode(bytes.fromhex(item)).decode("ascii")
            if key in _ID_FIELDS
            else _protobuf_json(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_protobuf_json(item) for item in value]
    return value


def _encode(requests_):
    message = ExportTraceServiceRequest()
    for request in requests_:
        for resource in request["resourceSpans"]:
            ParseDict(_protobuf_json(resource), message.resource_spans.add())
    return message.SerializeToString()


class _Transport:
    """Reuse the exporters' TLS, compression, credentials and connection lifecycle."""

    def __init__(self, config):
        self.grpc = config.otlp_protocol == "grpc"
        exporter = GrpcExporter if self.grpc else HttpExporter
        self.exporter = exporter(
            endpoint=config.get_trace_endpoint(), headers=config.otlp_headers
        )
        # New HTTP exporters delegate compression, timeouts and requests to a
        # client. Its transport disables redirects; older sessions need a guard.
        self._http_client = None
        if not self.grpc and not hasattr(self.exporter, "_export"):
            self._http_client = self.exporter._client
        elif not self.grpc:
            self.exporter._session.max_redirects = 0
        timeout_owner = self._http_client if self._http_client is not None else self.exporter
        self._timeout = min(float(timeout_owner._timeout), 10)

    def _send_http(self, payload, remaining):
        if self._http_client is not None:
            # Client.export() discards the protobuf partial-success response.
            response = self._http_client._submit(payload, remaining)
            if response.error is not None:
                raise response.error
            return response.status_code, response.content() if response.status_code == 200 else b""

        # The legacy exporter is private to one worker and compresses on send.
        self.exporter._timeout = remaining
        with self.exporter._export(payload) as response:
            return response.status_code, response.content if response.status_code == 200 else b""

    def send(self, payload, stopping):
        # The public export(spans) encodes ReadableSpan again, discarding the
        # archive projection. Use the same underlying OTLP transports with the
        # confirmed protobuf and inspect the receiver's partial-success result.
        deadline = time.monotonic() + self._timeout
        if self._http_client is not None:
            payload = self._http_client._compress(payload)
        for attempt in range(3):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            try:
                if self.grpc:
                    result = self.exporter._client.Export(
                        ExportTraceServiceRequest.FromString(payload),
                        metadata=self.exporter._headers,
                        timeout=remaining,
                    )
                else:
                    status, body = self._send_http(payload, remaining)
                    if status == 200:
                        result = ExportTraceServiceResponse.FromString(body)
                    elif status in {429, 502, 503, 504}:
                        result = None
                    else:
                        return False
                if result is not None:
                    return result.partial_success.rejected_spans == 0
            except grpc.RpcError as error:
                if error.code() not in getattr(
                    self.exporter, "_retryable_error_codes", _GRPC_RETRYABLE
                ):
                    return False
            except requests.TooManyRedirects:
                return False
            except (requests.ConnectionError, requests.Timeout):
                pass
            if attempt < 2 and stopping.wait(
                min(2**attempt, max(0, deadline - time.monotonic()))
            ):
                break
        return False

    def close(self):
        self.exporter.shutdown()


class TrajectoryMirror:
    """Queue confirmed OTLP batches without waiting on the collector in the file writer."""

    def __init__(self, config, *, queue_max_bytes):
        if queue_max_bytes <= 0:
            raise ValueError("Trajectory mirror queue budget must be positive")
        if any(
            "flags" not in descriptor.fields_by_name
            for descriptor in (Span.DESCRIPTOR, Span.Link.DESCRIPTOR)
        ):
            raise ValueError(
                "Full trajectory export requires opentelemetry-proto with span and link flags. "
                "Install the OpenTelemetry versions in the backend lockfile."
            )
        self._config = config
        self._limit = queue_max_bytes
        self._condition = Condition()
        self._pending = deque()
        self._bytes = 0
        self._submitted = self._finished = 0
        self._failures = self._reported_failures = 0
        self._stop = Event()
        self._shutdown_deadline = None
        self._execution = None
        self._transport = None

    def start(self, manager):
        with self._condition:
            if self._execution is not None or self._stop.is_set():
                raise RuntimeError("Trajectory mirror can be started only once")
            transport = _Transport(self._config)
            try:
                spec = ManagedThreadSpec(
                    "trajectory-otlp-mirror",
                    "infrastructure.trace",
                    close_hook=self._request_stop,
                )
                self._execution = manager.register_service(spec, self._work)
                self._transport = transport
                manager.start_service(self._execution.execution_id)
            except BaseException:
                self._stop.set()
                transport.close()
                raise

    def submit(self, requests):
        try:
            payload = _encode(requests)
        except (KeyError, TypeError, ValueError, ParseError, RecursionError):
            with self._condition:
                self._failures += 1
            logger.warning("trajectory.mirror_encoding_failed")
            return False
        with self._condition:
            if (
                self._execution is None
                or self._stop.is_set()
                or self._bytes + len(payload) > self._limit
                or len(self._pending) >= 10000
            ):
                self._failures += 1
                logger.warning("trajectory.mirror_batch_rejected")
                return False
            self._submitted += 1
            self._pending.append(payload)
            self._bytes += len(payload)
            self._condition.notify_all()
            return True

    def force_flush(self, timeout_millis=30000):
        with self._condition:
            target, reported = self._submitted, self._reported_failures
            if not self._condition.wait_for(
                lambda: self._finished >= target, max(0, timeout_millis) / 1000
            ):
                return False
            self._reported_failures = self._failures
            return self._failures == reported

    def _request_stop(self):
        with self._condition:
            if not self._stop.is_set():
                self._shutdown_deadline = time.monotonic() + 10
                self._stop.set()
                self._condition.notify_all()

    def shutdown(self):
        self._request_stop()
        if self._execution is not None and self._execution.future is not None:
            self._execution.future.result(timeout=30)

    def _work(self, cancel_event):
        try:
            while True:
                with self._condition:
                    self._condition.wait_for(
                        lambda: (
                            self._pending
                            or self._stop.is_set()
                            or cancel_event.is_set()
                        )
                    )
                    if not self._pending:
                        return
                    if (
                        self._shutdown_deadline is not None
                        and time.monotonic() >= self._shutdown_deadline
                    ):
                        self._failures += len(self._pending)
                        self._finished += len(self._pending)
                        self._pending.clear()
                        self._bytes = 0
                        self._condition.notify_all()
                        logger.warning("trajectory.mirror_drain_timeout")
                        return
                    payload = self._pending.popleft()
                token = context.attach(
                    context.set_value(context._SUPPRESS_INSTRUMENTATION_KEY, True)
                )
                try:
                    delivered = self._transport.send(payload, self._stop)
                except Exception:  # noqa: BLE001 - A transport fault must not stop delivery of later batches.
                    delivered = False
                finally:
                    context.detach(token)
                with self._condition:
                    if not delivered:
                        self._failures += 1
                        logger.warning("trajectory.mirror_delivery_failed")
                    self._bytes -= len(payload)
                    del payload
                    self._finished += 1
                    self._condition.notify_all()
        finally:
            self._transport.close()
