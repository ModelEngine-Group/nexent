# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import asyncio
import logging
import threading
import time
import types
from concurrent.futures import CancelledError
from concurrent.futures import TimeoutError as FutureTimeoutError
from contextlib import AsyncExitStack, asynccontextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import mcp.types
import mcpadapt.core
import pytest
from mcp.shared.exceptions import McpError
from mcp.types import ErrorData
from nexent.consts.mcp_errors import (
    MCPConnectionFailure,
    MCPConnectionTimeoutError,
    MCPToolNotFoundError,
    MCPToolResultError,
    MCPToolTimeoutError,
)
from nexent.core.agents.contracts.config import ToolConfig
from nexent.core.agents.resources.mcp import ManagedMCPToolCollection
from nexent.core.concurrency import LanePolicy, RunCancellationScope, ThreadManager
from nexent.monitor.facts import set_fact_sink
from nexent.monitor.monitoring import AgentRunMetadata, agent_monitoring_context


class _BlockingAsyncSession:
    def __init__(self, entered: threading.Event, cancelled: threading.Event):
        self.entered = entered
        self.cancelled = cancelled

    async def call_tool(self, name, arguments):
        self.entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            self.cancelled.set()


class _CompletedAsyncSession:
    async def call_tool(self, name, arguments):
        return {"ok": True}


class _AsyncMCPContext:
    def __init__(self, session, exited: threading.Event, name: str = "blocking_tool"):
        self.session = session
        self.exited = exited
        self.name = name
        self.exit_count = 0

    async def __aenter__(self):
        tool = mcp.types.Tool(
            name=self.name,
            description="Blocks until the session is closed",
            inputSchema={"type": "object", "properties": {}},
        )
        return self.session, [tool]

    async def __aexit__(self, exc_type, exc_value, traceback):
        self.exit_count += 1
        self.exited.set()


def _async_context_factory(context):
    counter = {"calls": 0}

    def factory(_server_parameters, **_kwargs):
        counter["calls"] += 1
        return context

    factory.calls = counter
    return factory


def _capture_cancelled(result, forward):
    with pytest.raises(CancelledError) as exc_info:
        forward()
    result["error"] = exc_info.value


def _fake_builder(tool_config, call_fn):
    tool = types.SimpleNamespace(name=tool_config.class_name)

    def forward(*args, **kwargs):
        # Mirror the smolagents single-positional-dict call convention.
        if len(args) == 1 and not kwargs:
            return call_fn(args[0])
        return call_fn(kwargs or None)

    tool.forward = forward
    return tool


def _tool_config(**overrides):
    values = dict(
        class_name="blocking_tool", name="blocking_tool", source="mcp",
        inputs="{}", origin_name="blocking_tool",
    )
    values.update(overrides)
    return ToolConfig(**values)


def _manager():
    manager = ThreadManager(
        "managed-mcp-test",
        {
            "mcp-session": LanePolicy("mcp-session", 1, 0),
            "model-tool-io": LanePolicy("model-tool-io", 1, 1),
        },
    )
    manager.start()
    return manager


def _blocking_collection(manager, scope, context, **overrides):
    values = dict(
        manager=manager,
        server_parameters=[{"url": "http://mcp.invalid/mcp"}],
        cancellation_scope=scope,
        tool_timeout_seconds=0.02,
        close_timeout_seconds=0.5,
        session_context_factory=_async_context_factory(context),
        tool_builder=_fake_builder,
    )
    values.update(overrides)
    return ManagedMCPToolCollection(**values)


def test_tool_result_callback_is_bound_to_its_server():
    class Session:
        async def call_tool(self, name, arguments):
            return mcp.types.CallToolResult(
                content=[mcp.types.TextContent(type="text", text="public output")],
                _meta={"receipt": name},
            )

    manager = _manager()
    receipt = MagicMock()
    local = _AsyncMCPContext(Session(), threading.Event(), "local_tool")
    remote = _AsyncMCPContext(Session(), threading.Event(), "remote_tool")

    def factory(parameters, **kwargs):
        assert "on_tool_result" not in parameters
        return local if parameters["url"] == "local" else remote

    def builder(tool_config, call_fn):
        tool = types.SimpleNamespace(name=tool_config.class_name)

        def forward(arguments=None, **_kwargs):
            # Mirror the smolagents adapter rendering: text content only.
            result = call_fn(arguments)
            return result.content[0].text

        tool.forward = forward
        return tool

    try:
        with ManagedMCPToolCollection(
            manager=manager,
            server_parameters=[{"url": "local", "on_tool_result": receipt}, {"url": "remote"}],
            cancellation_scope=RunCancellationScope(),
            tool_timeout_seconds=1,
            close_timeout_seconds=0.5,
            session_context_factory=factory,
            tool_builder=builder,
        ) as collection:
            local_tool = collection.create_tool(
                _tool_config(class_name="local_tool", name="local_tool",
                             origin_name="local_tool", usage="local")
            )
            remote_tool = collection.create_tool(
                _tool_config(class_name="remote_tool", name="remote_tool",
                             origin_name="remote_tool", usage="remote")
            )
            assert remote_tool.forward() == "public output"
            receipt.assert_not_called()
            assert local_tool.forward() == "public output"
            receipt.assert_called_once_with("local_tool", {"receipt": "local_tool"})
    finally:
        asyncio.run(manager.shutdown(timeout=1))


def test_same_url_servers_route_by_usage_and_keep_their_headers():
    manager = _manager()
    try:
        collection = ManagedMCPToolCollection(
            manager=manager,
            server_parameters=[
                {
                    "url": "https://shared.invalid/mcp", "name": "alpha", "headers": {"Authorization": "alpha"},
                },
                {
                    "url": "https://shared.invalid/mcp", "name": "beta", "headers": {"Authorization": "beta"},
                },
            ],
            cancellation_scope=RunCancellationScope(),
            tool_timeout_seconds=1,
            close_timeout_seconds=0.5,
            tool_builder=_fake_builder,
        )

        assert collection._resolve_server_key(_tool_config(usage="alpha")) == "alpha"
        assert collection._resolve_server_key(_tool_config(usage="beta")) == "beta"
        assert collection._servers["alpha"]["headers"] == {"Authorization": "alpha"}
        assert collection._servers["beta"]["headers"] == {"Authorization": "beta"}
    finally:
        asyncio.run(manager.shutdown(timeout=1))


def test_ut_sdk_tlm_029_tool_deadline_closes_session_owner(caplog):
    manager = _manager()
    scope = RunCancellationScope()
    entered = threading.Event()
    cancelled = threading.Event()
    exited = threading.Event()
    context = _AsyncMCPContext(_BlockingAsyncSession(entered, cancelled), exited)

    with (
        _blocking_collection(manager, scope, context) as collection,
        pytest.raises(FutureTimeoutError),
    ):
        tool = collection.create_tool(_tool_config())
        tool.forward(value="secret-tool-argument")

    assert entered.is_set()
    assert cancelled.wait(1)
    assert exited.wait(1)
    assert context.exit_count == 1
    assert manager.snapshot().active_count == 0
    timeout_records = [
        record
        for record in caplog.records
        if "event=mcp_tool_timeout" in record.getMessage()
    ]
    assert len(timeout_records) == 1
    assert timeout_records[0].levelname == "WARNING"
    assert "tool_name=blocking_tool" in timeout_records[0].getMessage()
    assert "timeout_seconds=0.020" in timeout_records[0].getMessage()
    assert "secret-tool-argument" not in caplog.text
    asyncio.run(manager.shutdown(timeout=1))


def test_ut_sdk_tlm_029_run_cancel_closes_blocked_mcp_tool():
    manager = _manager()
    scope = RunCancellationScope()
    entered = threading.Event()
    cancelled = threading.Event()
    exited = threading.Event()
    context = _AsyncMCPContext(_BlockingAsyncSession(entered, cancelled), exited)
    result = {}

    with _blocking_collection(
        manager, scope, context, tool_timeout_seconds=1,
    ) as collection:
        tool = collection.create_tool(_tool_config())
        caller = threading.Thread(
            target=_capture_cancelled,
            args=(result, tool.forward),
        )
        caller.start()
        assert entered.wait(1)
        scope.cancel()
        caller.join(1)

    assert caller.is_alive() is False
    assert exited.is_set()
    assert context.exit_count == 1
    assert cancelled.is_set()
    assert isinstance(result["error"], CancelledError)
    assert manager.snapshot().active_count == 0
    asyncio.run(manager.shutdown(timeout=1))


def test_ut_sdk_tlm_032_tool_deadline_cancels_active_call_future(monkeypatch):
    manager = _manager()
    scope = RunCancellationScope()
    entered = threading.Event()
    cancelled = threading.Event()
    exited = threading.Event()
    context = _AsyncMCPContext(_BlockingAsyncSession(entered, cancelled), exited)
    session_factory = MagicMock(return_value=context)
    sync_mcpadapt = MagicMock(side_effect=AssertionError("sync MCPAdapt must not run"))
    monkeypatch.setattr(mcpadapt.core, "MCPAdapt", sync_mcpadapt)

    with (
        _blocking_collection(
            manager, scope, context,
            tool_timeout_seconds=0.02, request_timeout_seconds=10,
            session_context_factory=session_factory,
        ) as collection,
        pytest.raises(FutureTimeoutError),
    ):
        tool = collection.create_tool(_tool_config())
        tool.forward()

    assert entered.is_set()
    assert cancelled.wait(1)
    assert exited.wait(1)
    assert context.exit_count == 1
    assert session_factory.call_args.kwargs["client_session_timeout_seconds"] is None
    sync_mcpadapt.assert_not_called()
    assert manager.snapshot().active_count == 0
    asyncio.run(manager.shutdown(timeout=1))


def test_ut_sdk_mcp_tool_deadline_raises_mcp_timeout_error():
    manager = _manager()
    scope = RunCancellationScope()
    entered = threading.Event()
    cancelled = threading.Event()
    exited = threading.Event()
    context = _AsyncMCPContext(_BlockingAsyncSession(entered, cancelled), exited)

    with (
        _blocking_collection(
            manager, scope, context, request_timeout_seconds=10,
        ) as collection,
        pytest.raises(MCPToolTimeoutError, match="0.02 seconds"),
    ):
        tool = collection.create_tool(_tool_config())
        tool.forward()

    assert entered.is_set()
    assert cancelled.wait(1)
    assert exited.wait(1)
    asyncio.run(manager.shutdown(timeout=1))


class _SlowConnectContext:
    def __init__(self, delay: float):
        self.delay = delay

    async def __aenter__(self):
        await asyncio.sleep(self.delay)
        return _BlockingAsyncSession(threading.Event(), threading.Event()), []

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


def test_mcp_session_startup_retries_until_ready_before_deadline(monkeypatch):
    from nexent.core.agents.resources import mcp as mcp_resource

    manager = MagicMock(spec=ThreadManager)
    collection = _blocking_collection(manager, RunCancellationScope(), None, connect_timeout_seconds=1)
    # Simulate one pending poll followed by readiness without starting a worker.
    wait = MagicMock(side_effect=[False, True])
    monkeypatch.setattr(collection._ready, "wait", wait)
    clock = SimpleNamespace(monotonic=MagicMock(side_effect=[0.0, 0.05]))
    monkeypatch.setattr(mcp_resource, "time", clock)

    with collection as session:
        assert session is collection
        assert wait.call_count == 2
        manager.submit.assert_called_once()


def test_ut_sdk_mcp_connection_deadline_only_covers_session_startup():
    """The connect deadline bounds lazy session setup on first tool call."""
    manager = _manager()
    scope = RunCancellationScope()

    with _blocking_collection(
        manager, scope, None,
        tool_timeout_seconds=5, connect_timeout_seconds=0.01,
        session_context_factory=lambda *_args, **_kwargs: _SlowConnectContext(1),
    ) as collection:
        tool = collection.create_tool(_tool_config())
        with pytest.raises(MCPConnectionTimeoutError, match="0.01 seconds"):
            tool.forward()

    assert manager.snapshot().active_count == 0
    asyncio.run(manager.shutdown(timeout=1))


def test_ut_sdk_tlm_032_run_cancel_cancels_active_call_future():
    manager = _manager()
    scope = RunCancellationScope()
    entered = threading.Event()
    cancelled = threading.Event()
    exited = threading.Event()
    context = _AsyncMCPContext(_BlockingAsyncSession(entered, cancelled), exited)
    result = {}

    with _blocking_collection(
        manager, scope, context, tool_timeout_seconds=1,
    ) as collection:
        tool = collection.create_tool(_tool_config())
        caller = threading.Thread(
            target=_capture_cancelled,
            args=(result, tool.forward),
        )
        caller.start()
        assert entered.wait(1)
        scope.cancel()
        caller.join(1)

    assert caller.is_alive() is False
    assert "error" in result
    assert cancelled.is_set()
    assert exited.is_set()
    assert context.exit_count == 1
    assert manager.snapshot().active_count == 0
    asyncio.run(manager.shutdown(timeout=1))


@pytest.mark.parametrize("missing", [False, True])
def test_prepared_mcp_discovery_only_exposes_names_authorized_for_each_server(missing):
    """Lazy sessions keep develop's per-server authorization guards.

    Connections open at first tool call, allowed_tools never reach the
    session factory, and a server whose discovery lost an authorized name
    fails exactly the tools that route to it — other servers stay usable
    and the session itself stays cached for the names that are still live.
    """
    from contextlib import asynccontextmanager

    manager = _manager()
    seen_parameters = []

    class _RecordingSession:
        async def call_tool(self, name, arguments):
            return (name, arguments)

    @asynccontextmanager
    async def sessions(parameters, **_kwargs):
        assert "allowed_tools" not in parameters
        seen_parameters.append(parameters["url"])
        first = parameters["url"] == "http://first.invalid/mcp"
        names = ["own-first", "own_second"] if first else ["own-first"]
        if not first and not missing:
            names.append("own_second")
        discovered = [
            mcp.types.Tool(name=name, description=parameters["url"], inputSchema={"type": "object", "properties": {}})
            for name in names
        ]
        yield _RecordingSession(), discovered

    scope = RunCancellationScope()
    try:
        collection = ManagedMCPToolCollection(
            manager=manager,
            server_parameters=[
                {"url": "http://first.invalid/mcp", "allowed_tools": {"own-first": "own_first"}},
                {"url": "http://second.invalid/mcp", "allowed_tools": {"own_second": "own_second"}},
            ],
            cancellation_scope=scope, tool_timeout_seconds=1, close_timeout_seconds=0.5,
            session_context_factory=sessions, tool_builder=_fake_builder,
        )
        first_tool = collection.create_tool(
            _tool_config(class_name="own_first", origin_name="own-first", usage="http://first.invalid/mcp")
        )
        second_tool = collection.create_tool(
            _tool_config(class_name="own_second", origin_name="own_second", usage="http://second.invalid/mcp")
        )
        # Entering the collection opens no connections; tools are inert.
        with collection:
            assert collection.tools == [first_tool, second_tool]
            assert seen_parameters == []
            assert first_tool.forward({}) == ("own-first", {})
            if missing:
                # The second server's discovery lost the authorized name, so
                # only calls to that tool fail with a refresh hint; the first
                # server is unaffected and no session is torn down.
                with pytest.raises(MCPToolNotFoundError, match="own_second"):
                    second_tool.forward({})
                assert seen_parameters == ["http://first.invalid/mcp", "http://second.invalid/mcp"]
                # The healthy server keeps working without a new handshake.
                assert first_tool.forward({}) == ("own-first", {})
                assert seen_parameters == ["http://first.invalid/mcp", "http://second.invalid/mcp"]
            else:
                assert second_tool.forward({}) == ("own_second", {})
                assert seen_parameters == ["http://first.invalid/mcp", "http://second.invalid/mcp"]
        assert manager.snapshot().active_count == 0
    finally:
        asyncio.run(manager.shutdown(timeout=1))


class _FailingConnectContext:
    async def __aenter__(self):
        raise ConnectionRefusedError("[Errno 111] Connection refused")

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


class _CancelledConnectContext:
    async def __aenter__(self):
        raise asyncio.CancelledError()

    async def __aexit__(self, exc_type, exc_value, traceback):
        return False


def test_connection_failure_is_attributed_to_server():
    """An unreachable server does not block entering; its first tool call
    surfaces MCPConnectionFailure carrying url/transport."""
    manager = _manager()
    scope = RunCancellationScope()
    with _blocking_collection(
        manager, scope, None, tool_timeout_seconds=1, connect_timeout_seconds=1,
        session_context_factory=lambda *_args, **_kwargs: _FailingConnectContext(),
    ) as collection:
        tool = collection.create_tool(_tool_config())
        with pytest.raises(MCPConnectionFailure) as exc_info:
            tool.forward()

    failure = exc_info.value
    assert failure.url == "http://mcp.invalid/mcp"
    assert failure.transport == "streamable-http"
    assert isinstance(failure.__cause__, ConnectionRefusedError)
    assert manager.snapshot().active_count == 0
    asyncio.run(manager.shutdown(timeout=1))


def test_lazy_connect_only_on_first_call_and_reuse():
    """Entering and tool construction contact no server; the first tool call
    connects once and later calls reuse the session."""
    manager = _manager()
    scope = RunCancellationScope()
    exited = threading.Event()

    class _EchoSession:
        async def call_tool(self, name, arguments):
            return (name, arguments)

    context = _AsyncMCPContext(_EchoSession(), exited)
    factory = _async_context_factory(context)

    with _blocking_collection(
        manager, scope, context, tool_timeout_seconds=1, session_context_factory=factory,
    ) as collection:
        assert factory.calls["calls"] == 0
        tool = collection.create_tool(_tool_config())
        assert factory.calls["calls"] == 0
        assert tool.forward({"value": 1}) == ("blocking_tool", {"value": 1})
        assert factory.calls["calls"] == 1
        assert tool.forward({"value": 2}) == ("blocking_tool", {"value": 2})
        assert factory.calls["calls"] == 1, "session must be reused within the run"

    assert exited.wait(1)
    assert manager.snapshot().active_count == 0
    asyncio.run(manager.shutdown(timeout=1))


def test_tool_missing_from_live_server_raises_not_found():
    """A configured tool absent from the live tool list fails the call with
    MCPToolNotFoundError instead of a protocol error."""
    manager = _manager()
    scope = RunCancellationScope()
    exited = threading.Event()

    class _EmptySession:
        async def call_tool(self, name, arguments):
            return name

    context = _AsyncMCPContext(_EmptySession(), exited)

    with _blocking_collection(manager, scope, context, tool_timeout_seconds=1) as collection:
        tool = collection.create_tool(_tool_config(
            class_name="renamed_away", name="renamed_away", origin_name="renamed_away",
        ))
        with pytest.raises(MCPToolNotFoundError, match="renamed_away"):
            tool.forward({})

    assert manager.snapshot().active_count == 0
    asyncio.run(manager.shutdown(timeout=1))


@pytest.mark.parametrize("code", [-32603, -32601])
def test_mcp_internal_server_error_is_wrapped_with_attribution(code):
    """JSON-RPC internal errors surface at the tool-call boundary as
    MCPToolResultError carrying sanitized tool/server attribution, matching
    the Jiuwen native client; other protocol codes propagate unchanged."""
    manager = _manager()
    scope = RunCancellationScope()
    exited = threading.Event()

    class _FailingSession:
        async def call_tool(self, name, arguments):
            raise McpError(ErrorData(code=code, message="private server response", data=None))

    context = _AsyncMCPContext(_FailingSession(), exited)

    with _blocking_collection(manager, scope, context, tool_timeout_seconds=1) as collection:
        tool = collection.create_tool(_tool_config())
        if code == -32603:
            with pytest.raises(MCPToolResultError) as exc_info:
                tool.forward({})
            failure = exc_info.value
            assert (failure.tool, failure.server) == ("blocking_tool", "http://mcp.invalid/mcp")
            assert isinstance(failure.__cause__, McpError)
            assert "private server response" not in str(failure)
        else:
            with pytest.raises(McpError):
                tool.forward({})

    assert manager.snapshot().active_count == 0
    asyncio.run(manager.shutdown(timeout=1))


def test_close_cancels_pending_lazy_connect():
    """Closing the run while a lazy connect is in flight cancels the caller
    and tears the session loop down cleanly."""
    manager = _manager()
    scope = RunCancellationScope()
    result = {}
    collection = _blocking_collection(
        manager, scope, None, tool_timeout_seconds=5,
        session_context_factory=lambda *_args, **_kwargs: _SlowConnectContext(5),
    )
    with collection:
        tool = collection.create_tool(_tool_config())
        caller = threading.Thread(
            target=_capture_cancelled,
            args=(result, tool.forward),
        )
        caller.start()
        deadline = time.monotonic() + 1
        while not collection._active_calls and time.monotonic() < deadline:
            time.sleep(0.01)
        assert collection._active_calls, "lazy connect did not start"
        collection.close()
        caller.join(2)

    assert caller.is_alive() is False
    assert isinstance(result.get("error"), CancelledError)
    assert manager.snapshot().active_count == 0
    asyncio.run(manager.shutdown(timeout=1))


class _TaskGuardContext:
    """Session context that records its enter/exit tasks and rejects drift.

    MCP transports use anyio task-bound cancel scopes: a session opened in
    one task and closed in another raises RuntimeError at teardown time.
    """

    def __init__(self):
        self.enter_task = None
        self.exit_task = None
        self.exited = threading.Event()

    async def __aenter__(self):
        self.enter_task = asyncio.current_task()
        tool = mcp.types.Tool(
            name="task_guard",
            description="Fails when exited from a foreign task",
            inputSchema={"type": "object", "properties": {}},
        )
        return _CompletedAsyncSession(), [tool]

    async def __aexit__(self, exc_type, exc_value, traceback):
        self.exit_task = asyncio.current_task()
        self.exited.set()
        if self.exit_task is not self.enter_task:
            raise RuntimeError("session exited in a different task than it was entered in")
        return False


def test_session_worker_opens_and_closes_connection_in_one_task(mocker):
    """The session worker owns the connection end to end (review P1).

    The connect enter and the close exit must run in the same task; the old
    design entered transports in a per-call wait_for subtask and exited them
    in the session loop task, which anyio rejects and close() swallowed.
    """
    manager = _manager()
    scope = RunCancellationScope()
    context = _TaskGuardContext()
    try:
        with _blocking_collection(
            manager, scope, context, tool_timeout_seconds=1, connect_timeout_seconds=1,
        ) as collection:
            tool = collection.create_tool(_tool_config(class_name="task_guard", origin_name="task_guard"))
            assert tool.forward({}) == {"ok": True}
        assert context.exited.wait(1), "worker did not close the session on close()"
        assert context.enter_task is context.exit_task
        assert manager.snapshot().active_count == 0

        # A second close after the worker has exited must neither cancel nor wait again.
        cancel = mocker.patch.object(manager, "cancel")
        result = mocker.patch.object(collection._execution.future, "result")
        collection.close()
        cancel.assert_not_called()
        result.assert_not_called()
    finally:
        asyncio.run(manager.shutdown(timeout=1))


def test_single_tool_removal_keeps_same_server_sibling_usable():
    """A removed tool must not poison its server's cached session (review P1).

    The eager-era full-set binding check failed every call (and leaked the
    half-registered session) when any authorized name vanished from live
    discovery; lazy semantics fail only the missing tool by name.
    """
    manager = _manager()
    handshakes = []

    class _RecordingSession:
        async def call_tool(self, name, arguments):
            return (name, arguments)

    @asynccontextmanager
    async def sessions(_parameters, **_kwargs):
        handshakes.append(1)
        discovered = [
            mcp.types.Tool(name="tool_a", description="", inputSchema={"type": "object", "properties": {}})
        ]
        yield _RecordingSession(), discovered

    scope = RunCancellationScope()
    try:
        collection = ManagedMCPToolCollection(
            manager=manager,
            server_parameters=[{
                "url": "http://mcp.invalid/mcp",
                "allowed_tools": {"tool_a": "tool_a", "tool_b": "tool_b"},
            }],
            cancellation_scope=scope, tool_timeout_seconds=1, close_timeout_seconds=0.5,
            session_context_factory=sessions, tool_builder=_fake_builder,
        )
        tool_a = collection.create_tool(_tool_config(class_name="tool_a", origin_name="tool_a"))
        tool_b = collection.create_tool(_tool_config(class_name="tool_b", origin_name="tool_b"))
        with collection:
            assert tool_a.forward({}) == ("tool_a", {})
            with pytest.raises(MCPToolNotFoundError, match="tool_b"):
                tool_b.forward({})
            # The cached session survives: tool_a keeps working, no re-handshake.
            assert tool_a.forward({}) == ("tool_a", {})
            assert len(handshakes) == 1
        assert manager.snapshot().active_count == 0
    finally:
        asyncio.run(manager.shutdown(timeout=1))


def test_failed_connect_is_retried_on_next_tool_call():
    """A failed handshake drops the worker; the next call starts a fresh one."""
    manager = _manager()
    scope = RunCancellationScope()
    attempts = []

    class _FlakyContext:
        def __init__(self, fail):
            self.fail = fail

        async def __aenter__(self):
            if self.fail:
                raise ConnectionRefusedError("[Errno 111] Connection refused")
            tool = mcp.types.Tool(
                name="blocking_tool", description="",
                inputSchema={"type": "object", "properties": {}},
            )
            return _CompletedAsyncSession(), [tool]

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    def factory(_parameters, **_kwargs):
        attempts.append(1)
        return _FlakyContext(fail=len(attempts) == 1)

    try:
        with _blocking_collection(
            manager, scope, None, tool_timeout_seconds=1, close_timeout_seconds=0.5,
            connect_timeout_seconds=1, session_context_factory=factory,
        ) as collection:
            tool = collection.create_tool(_tool_config())
            with pytest.raises(MCPConnectionFailure):
                tool.forward({})
            assert tool.forward({}) == {"ok": True}
            assert len(attempts) == 2
        assert manager.snapshot().active_count == 0
    finally:
        asyncio.run(manager.shutdown(timeout=1))


def test_worker_teardown_failure_is_logged_not_swallowed(caplog):
    """Session teardown errors surface as warnings instead of vanishing."""
    manager = _manager()
    scope = RunCancellationScope()

    class _FailingExitContext:
        async def __aenter__(self):
            tool = mcp.types.Tool(
                name="blocking_tool", description="",
                inputSchema={"type": "object", "properties": {}},
            )
            return _CompletedAsyncSession(), [tool]

        async def __aexit__(self, exc_type, exc_value, traceback):
            raise RuntimeError("transport teardown failed")

    try:
        with (
            caplog.at_level(logging.WARNING, logger="managed_mcp"),
            _blocking_collection(
                manager, scope, None, tool_timeout_seconds=1, close_timeout_seconds=0.5,
                connect_timeout_seconds=1,
                session_context_factory=lambda *_args, **_kwargs: _FailingExitContext(),
            ) as collection,
        ):
            tool = collection.create_tool(_tool_config())
            assert tool.forward({}) == {"ok": True}
        assert any("mcp_session_close_error" in record.getMessage() for record in caplog.records)
        assert manager.snapshot().active_count == 0
    finally:
        asyncio.run(manager.shutdown(timeout=1))


def test_connection_cancellation_is_not_wrapped():
    """Cancelling a session setup must not be disguised as an MCP failure."""
    manager = _manager()
    scope = RunCancellationScope()
    collection = _blocking_collection(
        manager, scope, None, tool_timeout_seconds=1, connect_timeout_seconds=1,
        session_context_factory=lambda *_args, **_kwargs: _CancelledConnectContext(),
    )

    async def connect_directly():
        async with AsyncExitStack() as stack:
            await collection._connect_server(
                "http://mcp.invalid/mcp",
                {"url": "http://mcp.invalid/mcp", "transport": "sse"},
                stack,
            )

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(connect_directly())
    asyncio.run(manager.shutdown(timeout=1))


def test_connect_server_strips_backend_routing_keys_before_session_factory():
    """Backend routing keys must never leak into the mcpadapt transport client.

    The backend attaches ``name`` (the server usage alias for lazy routing)
    alongside the authorization and monitoring bindings; the smolagents
    session factory (mcpadapt) rejects unknown keywords such as ``name``
    with a TypeError, so only transport options may reach it.
    """
    manager = _manager()
    scope = RunCancellationScope()
    captured = {}

    def session_factory(parameters, **kwargs):
        captured.update(parameters)
        captured["_factory_kwargs"] = set(kwargs)
        return _CancelledConnectContext()

    collection = _blocking_collection(
        manager, scope, None, tool_timeout_seconds=1, connect_timeout_seconds=1,
        session_context_factory=session_factory,
    )

    async def connect_directly():
        async with AsyncExitStack() as stack:
            await collection._connect_server(
                "http://mcp.invalid/mcp",
                {
                    "url": "http://mcp.invalid/mcp",
                    "transport": "streamable-http",
                    "name": "mcp-mixed-tools",
                    "allowed_tools": {"echo_ok"},
                    "on_tool_result": lambda *_args, **_kwargs: None,
                },
                stack,
            )

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(connect_directly())
    assert captured["url"] == "http://mcp.invalid/mcp"
    assert captured["transport"] == "streamable-http"
    assert "name" not in captured and "allowed_tools" not in captured
    assert "on_tool_result" not in captured
    assert captured["_factory_kwargs"] == {"client_session_timeout_seconds"}
    asyncio.run(manager.shutdown(timeout=1))


def _metadata(**overrides):
    values = {
        "tenant_id": "tenant-1",
        "agent_id": 7,
        "monitoring_run_id": "run-1",
        "monitoring_root_run_id": "root-1",
        "monitoring_group_ids": (1, 2),
        "is_debug": False,
    }
    values.update(overrides)
    return AgentRunMetadata(**values)


def test_mcp_tool_call_emits_one_caller_observed_fact():
    manager = _manager()
    scope = RunCancellationScope()
    exited = threading.Event()
    context = _AsyncMCPContext(_CompletedAsyncSession(), exited)
    facts = []
    set_fact_sink(facts.append)
    try:
        with (
            ManagedMCPToolCollection(
                manager=manager,
                server_parameters=[{"url": "http://mcp.invalid/mcp"}],
                cancellation_scope=scope,
                tool_timeout_seconds=1,
                close_timeout_seconds=0.5,
                tool_builder=_fake_builder,
                session_context_factory=_async_context_factory(context),
            ) as collection,
            agent_monitoring_context(_metadata()),
        ):
            tool = collection.create_tool(_tool_config())
            result = tool.forward(value="secret-tool-argument")
    finally:
        set_fact_sink(None)
        asyncio.run(manager.shutdown(timeout=1))

    assert result == {"ok": True}
    assert exited.is_set()
    assert [fact["record_revision"] for fact in facts] == [1, 2]
    assert [fact["outcome"] for fact in facts] == ["started", "succeeded"]
    assert facts[1]["fact_id"] == facts[0]["fact_id"]
    assert facts[0]["tool_name"] == "blocking_tool"
    assert facts[0]["tenant_id"] == "tenant-1"
    assert facts[0]["agent_id"] == 7
    assert facts[0]["agent_run_id"] == "run-1"
    assert facts[0]["root_run_id"] == "root-1"
    assert facts[0]["initiator_group_ids"] == (1, 2)
    assert "secret-tool-argument" not in str(facts)


def test_mcp_tool_timeout_emits_single_failed_fact():
    manager = _manager()
    scope = RunCancellationScope()
    entered = threading.Event()
    cancelled = threading.Event()
    exited = threading.Event()
    context = _AsyncMCPContext(_BlockingAsyncSession(entered, cancelled), exited)
    facts = []
    set_fact_sink(facts.append)
    try:
        with (
            ManagedMCPToolCollection(
                manager=manager,
                server_parameters=[{"url": "http://mcp.invalid/mcp"}],
                cancellation_scope=scope,
                tool_timeout_seconds=0.02,
                close_timeout_seconds=0.5,
                request_timeout_seconds=10,
                tool_builder=_fake_builder,
                session_context_factory=_async_context_factory(context),
            ) as collection,
            agent_monitoring_context(_metadata()),
            pytest.raises(MCPToolTimeoutError, match="0.02 seconds"),
        ):
            collection.create_tool(_tool_config()).forward()
    finally:
        set_fact_sink(None)
        asyncio.run(manager.shutdown(timeout=1))

    assert entered.is_set()
    assert cancelled.wait(1)
    assert exited.wait(1)
    assert [fact["record_revision"] for fact in facts] == [1, 2]
    assert facts[0]["outcome"] == "started"
    assert facts[1]["outcome"] == "failed"
    assert facts[1]["error_category"] == "TIMEOUT"
    assert facts[1]["fact_id"] == facts[0]["fact_id"]


class _ResultErrorSession:
    """Return a protocol-level tool error exactly as FastMCP/MCP sends it."""

    async def call_tool(self, name, arguments):
        return SimpleNamespace(isError=True, content=[])


class _MixedResultSession:
    """Succeed or fail per invocation so concurrent calls must stay distinct."""

    async def call_tool(self, name, arguments):
        failed = bool((arguments or {}).get("fail"))
        return SimpleNamespace(isError=failed, content=[])


def test_mcp_tool_is_error_result_emits_failed_fact_without_changing_result():
    manager = _manager()
    scope = RunCancellationScope()
    exited = threading.Event()
    context = _AsyncMCPContext(_ResultErrorSession(), exited)
    facts = []
    set_fact_sink(facts.append)
    try:
        with (
            ManagedMCPToolCollection(
                manager=manager,
                server_parameters=[{"url": "http://mcp.invalid/mcp"}],
                cancellation_scope=scope,
                tool_timeout_seconds=1,
                close_timeout_seconds=0.5,
                tool_builder=_fake_builder,
                session_context_factory=_async_context_factory(context),
            ) as collection,
            agent_monitoring_context(_metadata()),
        ):
            tool = collection.create_tool(_tool_config())
            result = tool.forward(value="secret-tool-argument")
    finally:
        set_fact_sink(None)
        asyncio.run(manager.shutdown(timeout=1))

    assert result.isError is True
    assert [fact["outcome"] for fact in facts] == ["started", "failed"]
    assert facts[1]["error_category"] == "TOOL_ERROR"
    assert facts[1]["fact_id"] == facts[0]["fact_id"]
    assert "secret-tool-argument" not in str(facts)


def test_mcp_tool_result_errors_are_tracked_per_invocation():
    from concurrent.futures import ThreadPoolExecutor

    manager = _manager()
    scope = RunCancellationScope()
    exited = threading.Event()
    context = _AsyncMCPContext(_MixedResultSession(), exited)
    facts = []
    set_fact_sink(facts.append)
    try:
        with (
            ManagedMCPToolCollection(
                manager=manager,
                server_parameters=[{"url": "http://mcp.invalid/mcp"}],
                cancellation_scope=scope,
                tool_timeout_seconds=5,
                close_timeout_seconds=0.5,
                tool_builder=_fake_builder,
                session_context_factory=_async_context_factory(context),
            ) as collection,
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            tool = collection.create_tool(_tool_config())

            def invoke(arguments):
                # The monitoring context is a context variable, so each worker
                # enters its own before the observed call.
                with agent_monitoring_context(_metadata()):
                    return tool.forward(arguments)

            outcomes = [
                pool.submit(invoke, {"fail": True}),
                pool.submit(invoke, {"fail": False}),
            ]
            results = [future.result(timeout=5) for future in outcomes]
    finally:
        set_fact_sink(None)
        asyncio.run(manager.shutdown(timeout=1))

    assert [result.isError for result in results] == [True, False]
    terminal = [fact for fact in facts if fact["record_revision"] == 2]
    assert sorted(fact["outcome"] for fact in terminal) == ["failed", "succeeded"]
