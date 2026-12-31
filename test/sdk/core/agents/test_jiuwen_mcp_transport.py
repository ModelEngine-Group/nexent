# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit regressions for native MCP transport configuration."""

import asyncio
from concurrent.futures import Future
from contextlib import nullcontext
from types import SimpleNamespace
from threading import Event
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from mcp.shared.exceptions import McpError
from mcp.types import ErrorData
from openjiuwen.core.foundation.tool.mcp.base import McpServerConfig

from nexent.consts.mcp_errors import MCPConnectionFailure, MCPConnectionTimeoutError, MCPToolResultError, classify_mcp_failure
from nexent.core.agents.cores.jiuwen.mcp import JiuwenMCPCollection, _ConfiguredNativeClient, _ManagedNativeClient
from nexent.core.agents.cores.jiuwen.errors import failure_error
from nexent.core.concurrency import RunCancellationScope


def test_session_worker_does_not_replace_recorded_connection_error_with_cleanup_error():
    owner = JiuwenMCPCollection(
        observe=lambda *_: None,
        manager=MagicMock(),
        server_parameters=[],
        cancellation_scope=RunCancellationScope(),
        tool_timeout_seconds=3,
        close_timeout_seconds=1,
    )
    original = ValueError("original connection failure")

    async def failed_session():
        owner._startup_error = original
        raise RuntimeError("cleanup failure")

    owner._run_async_session = failed_session
    with pytest.raises(RuntimeError, match="cleanup failure"):
        owner._run_session(Event())
    assert owner._startup_error is original
    assert owner._ready.is_set()


@pytest.mark.asyncio
async def test_native_disconnect_preserves_transport_exception_and_clears_session():
    client = _ConfiguredNativeClient(
        McpServerConfig(server_name="fixture", server_path="http://fixture/mcp", client_type="streamable-http"), None
    )
    original = RuntimeError("transport group failure")
    client._exit_stack = MagicMock(aclose=AsyncMock(side_effect=original))
    with pytest.raises(RuntimeError) as found:
        await client.disconnect(timeout=1)
    assert found.value is original
    assert client._session is None and client._is_disconnected


@pytest.mark.asyncio
@pytest.mark.parametrize("cleanup_error", [asyncio.CancelledError(), RuntimeError("cleanup")])
async def test_connection_diagnostic_survives_task_bound_cleanup(monkeypatch, cleanup_error):
    original = httpx.HTTPStatusError(
        "private authentication response",
        request=httpx.Request("POST", "http://fixture/mcp"),
        response=httpx.Response(401),
    )
    client = MagicMock(connect=AsyncMock(side_effect=original), disconnect=AsyncMock(side_effect=cleanup_error))
    monkeypatch.setattr("nexent.core.agents.cores.jiuwen.mcp._ConfiguredNativeClient", lambda *_: client)
    owner = JiuwenMCPCollection(
        observe=lambda *_: None,
        manager=MagicMock(),
        server_parameters=[{"url": "http://fixture/mcp", "transport": "streamable-http"}],
        cancellation_scope=RunCancellationScope(),
        tool_timeout_seconds=3,
        close_timeout_seconds=1,
    )
    # The session worker owns the stack: the connect diagnostic reaches the
    # waiting caller as MCPConnectionFailure, and a failing disconnect during
    # the worker's own cleanup is logged instead of replacing the diagnostic.
    with pytest.raises(MCPConnectionFailure):
        await asyncio.wait_for(owner._ensure_session_coro("http://fixture/mcp"), timeout=2)
    error = owner._connect_errors["http://fixture/mcp"]
    assert isinstance(error, MCPConnectionFailure)
    assert classify_mcp_failure(error)[0] == "auth_failed"
    # The failed worker dropped itself so the next call retries the handshake.
    assert owner._workers == {}
    await _wait_for_disconnect(client)


async def _wait_for_disconnect(client):
    """The worker finishes its own cleanup right after releasing the waiter."""
    for _ in range(200):
        if client.disconnect.await_count:
            return
        await asyncio.sleep(0.01)
    assert client.disconnect.await_count >= 1


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["streamable-http", "sse"])
async def test_native_transport_preserves_headers_factory_and_session(monkeypatch, transport):
    headers = {"Authorization": "fixture-token"}
    http_client = MagicMock()
    factory = MagicMock(return_value=http_client)
    stream_context = MagicMock()
    open_http = MagicMock(return_value=stream_context)
    open_sse = MagicMock(return_value=stream_context)
    session = MagicMock(initialize=AsyncMock())
    create_session = MagicMock(return_value=session)
    monkeypatch.setattr("mcp.client.streamable_http.streamable_http_client", open_http)
    monkeypatch.setattr("mcp.client.sse.sse_client", open_sse)
    monkeypatch.setattr("mcp.ClientSession", create_session)
    client = _ConfiguredNativeClient(
        McpServerConfig(
            server_name="fixture",
            server_path="http://fixture/mcp",
            client_type=transport,
            auth_headers=headers,
        ),
        factory,
    )
    streams = (MagicMock(), MagicMock(), MagicMock())
    client._exit_stack = MagicMock(
        enter_async_context=AsyncMock(
            side_effect=[http_client, streams, session] if transport == "streamable-http" else [streams, session],
        )
    )
    assert await client.connect(timeout=3)
    session.initialize.assert_awaited_once()
    create_session.assert_called_once_with(streams[0], streams[1])
    if transport == "streamable-http":
        factory.assert_called_once()
        assert factory.call_args.kwargs["headers"] == headers
        assert factory.call_args.kwargs["timeout"].connect == 3
        open_http.assert_called_once_with("http://fixture/mcp", http_client=http_client)
        assert client._exit_stack.enter_async_context.call_args_list[0].args[0] is http_client
        open_sse.assert_not_called()
    else:
        open_sse.assert_called_once_with(
            "http://fixture/mcp", headers=headers, timeout=3, httpx_client_factory=factory
        )
        factory.assert_not_called()
        open_http.assert_not_called()


@pytest.mark.asyncio
async def test_false_connect_result_records_timeout_and_disconnects_owner(monkeypatch):
    client = MagicMock(connect=AsyncMock(return_value=False), disconnect=AsyncMock())
    monkeypatch.setattr("nexent.core.agents.cores.jiuwen.mcp._ConfiguredNativeClient", lambda *_: client)
    owner = JiuwenMCPCollection(observe=lambda *_: None, manager=MagicMock(),
        server_parameters=[{"url": "http://fixture/mcp", "transport": "streamable-http"}],
        cancellation_scope=RunCancellationScope(), tool_timeout_seconds=3,
        connect_timeout_seconds=2, close_timeout_seconds=1,
    )
    # connect() returning False surfaces as a connection timeout to the
    # waiting caller, and the worker still disconnects the half-open client.
    with pytest.raises(MCPConnectionTimeoutError):
        await asyncio.wait_for(owner._ensure_session_coro("http://fixture/mcp"), timeout=2)
    error = owner._connect_errors["http://fixture/mcp"]
    assert isinstance(error, MCPConnectionTimeoutError)
    assert classify_mcp_failure(error)[0] == "timeout"
    client.connect.assert_awaited_once_with(timeout=2)
    client.list_tools.assert_not_called()
    await _wait_for_disconnect(client)
    client.disconnect.assert_awaited_once_with(timeout=1)
    assert owner.tools == []
    assert owner._workers == {}


@pytest.mark.asyncio
async def test_successful_disconnect_closes_stack_and_clears_all_transport_references():
    client = _ConfiguredNativeClient(
        McpServerConfig(server_name="fixture", server_path="http://fixture/mcp", client_type="streamable-http"), None
    )
    client._exit_stack = MagicMock(aclose=AsyncMock())
    client._session, client._client, client._read, client._write = (object() for _ in range(4))
    client._is_disconnected = False
    assert await client.disconnect(timeout=1) is True
    client._exit_stack.aclose.assert_awaited_once()
    assert (client._session, client._client, client._read, client._write) == (None, None, None, None)
    assert client._is_disconnected is True


@pytest.mark.parametrize("lang,expected", [("zh", "执行失败"), ("en", "execution failed")])
def test_mcp_server_internal_error_is_execution_failure_without_payload_leak(lang, expected):
    inner = McpError(ErrorData(code=-32603, message="Cannot read secret-private texture", data=None))
    tool_error = MCPToolResultError(tool="chart", server="http://fixture/mcp")
    tool_error.__cause__ = inner
    outer = RuntimeError("native wrapper")
    outer.__cause__ = tool_error
    result = failure_error(outer, request_id="run", lang=lang, source="mcp", name="chart")
    assert result.category == "mcp_tool_error"
    assert expected in result.safe_message
    assert "http://fixture/mcp" in result.safe_message
    assert "secret-private" not in result.safe_message
    assert not result.retryable


@pytest.mark.asyncio
@pytest.mark.parametrize("code,category", [(-32603, "tool_error"), (-32601, "protocol_error"),
                                         (-32602, "protocol_error")])
async def test_internal_error_is_marked_only_after_dispatch(monkeypatch, code, category):
    original = McpError(ErrorData(code=code, message="private server response", data=None))
    pending = Future()
    pending.set_exception(original)
    manager = MagicMock()
    manager.submit.return_value = SimpleNamespace(future=pending)
    owner = SimpleNamespace(cancellation_scope=RunCancellationScope(), manager=manager,
                            tool_timeout_seconds=1, user_context={}, _call_tool=MagicMock(), request_close=MagicMock())
    monkeypatch.setattr("nexent.core.agents.cores.jiuwen.mcp.observe_mcp_tool_call",
                        lambda *args: nullcontext(MagicMock()))
    client = _ManagedNativeClient(owner, MagicMock(), "remote", server_url="http://fixture/mcp")
    expected = MCPToolResultError if code == -32603 else McpError
    with pytest.raises(expected) as failure:
        await client.call_tool("remote", {})
    assert classify_mcp_failure(failure.value)[0] == category
    assert classify_mcp_failure(original)[0] == "protocol_error"
    if code == -32603:
        # The boundary carries sanitized tool/server attribution; the raw
        # protocol payload stays on __cause__, out of user-facing messages.
        assert (failure.value.tool, failure.value.server) == ("remote", "http://fixture/mcp")
        assert failure.value.__cause__ is original
        assert "private server response" not in str(failure.value)
    else:
        assert failure.value is original


@pytest.mark.asyncio
async def test_is_error_result_finishes_observation_with_attribution(monkeypatch):
    # The isError branch does not raise: the observation carries the failure
    # out-of-band, with the tool/server attribution attached.
    result = SimpleNamespace(isError=True, content=[])
    pending = Future()
    pending.set_result(result)
    manager = MagicMock()
    manager.submit.return_value = SimpleNamespace(future=pending)
    owner = SimpleNamespace(cancellation_scope=RunCancellationScope(), manager=manager,
                            tool_timeout_seconds=1, user_context={}, _call_tool=MagicMock(), request_close=MagicMock())
    observation = MagicMock()
    monkeypatch.setattr("nexent.core.agents.cores.jiuwen.mcp.observe_mcp_tool_call",
                        lambda *args: nullcontext(observation))
    client = _ManagedNativeClient(owner, MagicMock(), "remote", server_url="http://fixture/mcp")
    returned = await client.call_tool("remote", {})
    assert returned is result
    finished = observation.finish.call_args.args[0]
    assert isinstance(finished, MCPToolResultError)
    assert (finished.tool, finished.server) == ("remote", "http://fixture/mcp")
