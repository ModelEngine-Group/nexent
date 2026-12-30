# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""MCP startup diagnostics at the Agent run boundary."""

import socket
from types import SimpleNamespace

import httpx
import pytest

from nexent.consts.mcp_errors import MCPConnectionFailure
from nexent.core.agents.orchestration.entry import _agent_run_error_message


def _run_info(lang):
    return SimpleNamespace(observer=SimpleNamespace(lang=lang), mcp_request_timeout_seconds=4)


@pytest.mark.parametrize(
    ("lang", "expected"),
    [
        ("zh", "MCP 服务连接失败，请检查服务地址和网络。"),
        ("en", "MCP connection failed. Check the endpoint and network."),
    ],
    ids=["zh", "en"],
)
@pytest.mark.parametrize("hosts", [None, ["https://example.invalid/mcp"]], ids=["no-host", "configured"])
def test_legacy_connection_error_without_a_cause_does_not_claim_timeout(lang, expected, hosts):
    error = RuntimeError("Couldn't connect to the MCP server: private details")
    assert _agent_run_error_message(_run_info(lang), hosts, error) == expected


@pytest.mark.parametrize(
    ("cause", "hint"),
    [
        (socket.gaierror("private details"), "DNS"),
        (httpx.InvalidURL("private details"), "地址"),
        (httpx.ConnectTimeout("private details"), "连接超时"),
    ],
)
def test_legacy_connection_error_prefers_the_underlying_failure(cause, hint):
    error = RuntimeError("Couldn't connect to the MCP server")
    error.__cause__ = cause

    message = _agent_run_error_message(_run_info("zh"), ["https://example.invalid/mcp?token=private"], error)
    assert hint in message
    assert "private" not in message


def test_handshake_timeout_uses_the_connection_message():
    error = MCPConnectionFailure("https://example.invalid/mcp", "streamable-http")
    error.__cause__ = ExceptionGroup("session", [httpx.ReadTimeout("")])
    message = _agent_run_error_message(_run_info("en"), [error.url], error)
    assert "MCP connection timed out" in message


def test_unrelated_timeout_keeps_the_agent_fallback():
    message = _agent_run_error_message(_run_info("en"), ["https://example.invalid/mcp"], TimeoutError())
    assert message == "Run Agent Error: TimeoutError"
