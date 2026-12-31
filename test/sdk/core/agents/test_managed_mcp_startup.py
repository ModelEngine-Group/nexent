# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise MCP startup without relying on worker scheduling."""

import pytest

from nexent.consts.mcp_errors import MCPConnectionTimeoutError
from nexent.core.agents.resources.mcp import ManagedMCPToolCollection
from nexent.core.concurrency import RunCancellationScope, ThreadManager


@pytest.fixture
def session(mocker):
    manager = mocker.Mock(spec=ThreadManager)
    manager.submit.return_value.future.done.return_value = False
    scope = mocker.Mock(spec=RunCancellationScope, cancelled=False)
    collection = ManagedMCPToolCollection(
        manager=manager,
        server_parameters=[{"url": "http://mcp.invalid/mcp"}],
        cancellation_scope=scope,
        connect_timeout_seconds=1,
        tool_timeout_seconds=5,
        close_timeout_seconds=1,
    )
    mocker.patch.object(collection._ready, "wait", side_effect=[False, True])
    return collection


def test_startup_keeps_waiting_before_deadline(session, mocker):
    clock = mocker.patch("nexent.core.agents.resources.mcp.time")
    clock.monotonic.side_effect = [10, 10.5]
    with session as active:
        assert active is session
        assert session._ready.wait.call_count == 2
        session.manager.cancel.assert_not_called()


@pytest.mark.parametrize("cancelled, error", [(False, MCPConnectionTimeoutError), (True, RuntimeError)])
def test_pending_startup_releases_worker_on_timeout_or_cancellation(session, mocker, cancelled, error):
    clock = mocker.patch("nexent.core.agents.resources.mcp.time")
    clock.monotonic.side_effect = [10, 11]
    scope = session.cancellation_scope
    scope.cancelled = cancelled
    with pytest.raises(error) as raised:
        with session:
            pytest.fail("A stopped session must not become available")
    assert type(raised.value) is error
    session.manager.cancel.assert_called_once()
    scope.unregister_closer.assert_called_once_with(scope.register_closer.return_value)
