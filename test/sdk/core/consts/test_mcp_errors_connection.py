# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Connection diagnostics for lazy MCP sessions and wrapped transport errors."""

import socket
import sys

import httpx
import pytest
from mcp.shared.exceptions import McpError
from mcp.types import ErrorData

from nexent.consts.mcp_errors import (
    MCPConnectionFailure,
    classify_mcp_failure,
    is_mcp_connection_timeout_error,
    is_mcp_timeout_error,
    mcp_failure_message,
)


def _session_failure(leaf):
    failure = MCPConnectionFailure("https://example.invalid/mcp?token=private", "streamable-http")
    failure.__cause__ = ExceptionGroup("session setup", [leaf])
    return failure


def _http_error(status):
    request = httpx.Request("POST", "https://example.invalid/mcp?token=private")
    return httpx.HTTPStatusError("request failed", request=request, response=httpx.Response(status, request=request))


@pytest.mark.parametrize(
    "leaf",
    [
        pytest.param(TimeoutError(), id="asyncio-timeout"),
        pytest.param(httpx.ConnectTimeout(""), id="connect"),
        pytest.param(httpx.ReadTimeout(""), id="read"),
        pytest.param(_http_error(408), id="http-408"),
        pytest.param(_http_error(504), id="http-504"),
    ],
)
def test_handshake_timeout_preserves_the_connection_phase(leaf):
    error = _session_failure(leaf)

    assert classify_mcp_failure(error) == ("timeout", leaf)
    assert is_mcp_connection_timeout_error(error)
    assert not is_mcp_timeout_error(error)


@pytest.mark.parametrize("leaf", [TimeoutError(), httpx.ReadTimeout("local request")])
def test_unrelated_timeout_does_not_interrupt_agent_execution(leaf):
    assert not is_mcp_connection_timeout_error(leaf)
    assert not is_mcp_timeout_error(leaf)


def test_session_context_does_not_extend_to_sibling_failures():
    group = ExceptionGroup("worker", [_session_failure(RuntimeError()), TimeoutError()])
    assert classify_mcp_failure(group)[0] is None
    assert not is_mcp_connection_timeout_error(group)


def test_session_falls_back_to_safe_text_matching_without_httpx(monkeypatch):
    monkeypatch.setitem(sys.modules, "httpx", None)
    error = _session_failure(RuntimeError("getaddrinfo failed"))
    assert not is_mcp_connection_timeout_error(error)
    assert classify_mcp_failure(error)[0] == "dns_failure"


@pytest.mark.parametrize("kind", [httpx.InvalidURL, httpx.UnsupportedProtocol])
def test_malformed_address_never_reports_a_fabricated_http_status(kind):
    leaf = kind("private URL details")
    error = _session_failure(leaf)
    category, cause = classify_mcp_failure(error)

    assert category == "invalid_address"
    assert cause is leaf
    for lang, hint in (("zh", "地址"), ("en", "URL")):
        message = mcp_failure_message(category, lang, server=error.url, leaf=cause)
        assert hint in message
        assert "404" not in message and "private" not in message


def test_connect_error_preserves_nested_dns_failure():
    dns = socket.gaierror(socket.EAI_NONAME, "private DNS details")
    wrapper = httpx.ConnectError("All connection attempts failed")
    wrapper.__cause__ = dns

    assert classify_mcp_failure(_session_failure(wrapper)) == ("dns_failure", dns)


def test_connect_error_with_only_dns_text_is_not_a_refused_port():
    error = httpx.ConnectError("[Errno 11001] getaddrinfo failed")
    assert classify_mcp_failure(_session_failure(error)) == ("dns_failure", error)


def test_connect_error_keeps_the_existing_fallback_when_no_cause_survives():
    error = httpx.ConnectError("All connection attempts failed")
    assert classify_mcp_failure(_session_failure(error)) == ("connection_refused", error)


def test_terminated_session_suggests_checking_endpoint_without_inventing_http_status():
    leaf = McpError(ErrorData(code=32600, message="Session terminated", data={"token": "private"}))
    error = _session_failure(leaf)
    category, cause = classify_mcp_failure(error)

    assert category == "session_terminated"
    assert cause is leaf
    for lang, hint, action in (("zh", "会话", "地址"), ("en", "session", "URL")):
        message = mcp_failure_message(category, lang, server=error.url, leaf=cause)
        assert hint in message and action in message
        assert "404" not in message and "private" not in message


@pytest.mark.parametrize(("code", "message"), [(-32600, "Session terminated"), (32600, "Invalid request")])
def test_other_protocol_errors_keep_their_category(code, message):
    leaf = McpError(ErrorData(code=code, message=message))
    assert classify_mcp_failure(_session_failure(leaf)) == ("protocol_error", leaf)
