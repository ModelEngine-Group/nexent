# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Transport failure type, rather than private text, controls bounded replay."""

import ssl
from dataclasses import asdict

import httpx
import pytest

from nexent.core.model_service.errors import normalize_model_error
from nexent.core.model_service.http_sender import HttpRequestSender
from nexent.core.model_service.http_contracts import ModelTransportError
from test_http_sender import clients as clients, request


def chained(outer, cause):
    outer.__cause__ = cause
    return outer


@pytest.mark.parametrize("cause", [ssl.SSLEOFError("private-token"), ssl.SSLZeroReturnError("private-token")])
def test_closed_tls_connection_is_retryable_transport_failure(cause):
    error = HttpRequestSender._failure(chained(httpx.ConnectError("private-token"), cause))
    assert error.category == "HTTP_NETWORK_ERROR"
    normalized = normalize_model_error(error, request_id="fixture")
    assert normalized.category == "MODEL_NETWORK_ERROR" and normalized.retryable
    assert "private-token" not in str(error) + normalized.model_dump_json()


def test_typed_timeout_takes_precedence_over_handled_ssl_context():
    error = httpx.ReadTimeout("private-token")
    error.__context__ = ssl.SSLError("previous private error")
    assert HttpRequestSender._failure(error).category == "HTTP_TIMEOUT"


@pytest.mark.parametrize("cause", [ssl.SSLCertVerificationError("private-token"), ssl.SSLError("private-token")])
def test_certificate_and_protocol_errors_remain_fatal(cause):
    error = HttpRequestSender._failure(chained(httpx.ConnectError("private-token"), cause))
    normalized = normalize_model_error(error, request_id="fixture")
    assert error.category == "HTTP_TLS_ERROR" and not normalized.retryable
    assert "private-token" not in str(error) + normalized.model_dump_json()


@pytest.mark.asyncio
@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("kind,phase,category", [
    ("eof", "tls_handshake", "HTTP_NETWORK_ERROR"),
    ("certificate", "tls_handshake", "HTTP_TLS_ERROR"),
    ("timeout", "response_headers", "HTTP_TIMEOUT"),
])
async def test_sender_keeps_safe_phase_diagnostics_and_closes_client(clients, asynchronous, kind, phase, category):
    event = "connection.start_tls.started" if phase == "tls_handshake" else "http11.receive_response_headers.started"

    def failure(wire):
        private = "Bearer dummy-private https://private.test/?key=dummy-private"
        if kind == "timeout":
            return httpx.ReadTimeout(private, request=wire)
        cause = ssl.SSLEOFError(private) if kind == "eof" else ssl.SSLCertVerificationError(private)
        return chained(httpx.ConnectError(private, request=wire), cause)

    def sync_handler(wire):
        wire.extensions["trace"](event, {})
        raise failure(wire)

    async def async_handler(wire):
        await wire.extensions["trace"](event, {})
        raise failure(wire)

    owned = clients(async_handler if asynchronous else sync_handler)
    sender = HttpRequestSender(lambda _: {"authorization": "Bearer dummy-private"})
    with pytest.raises(ModelTransportError) as caught:
        if asynchronous:
            await sender.ainvoke(request())
        else:
            sender.invoke(request())
    assert caught.value.category == category
    diagnostic = caught.value.diagnostics
    assert diagnostic.phase == phase and diagnostic.elapsed_seconds >= 0
    assert diagnostic.timeout_seconds == 10
    assert diagnostic.exception_type == ("ReadTimeout" if kind == "timeout" else "ConnectError")
    assert "dummy-private" not in str(asdict(diagnostic)) + str(caught.value)
    assert all(client.is_closed for client in owned)
