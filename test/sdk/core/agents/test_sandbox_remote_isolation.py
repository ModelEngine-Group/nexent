# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from nexent.core.agents.resources.mcp import ManagedMCPToolCollection
from nexent.core.agents.sandbox.execution_policy import RemoteIsolationUnavailableError
from nexent.core.concurrency import RunCancellationScope


@pytest.mark.parametrize("require_isolation", [True, False])
def test_mcp_isolation_check_precedes_session_submission(mocker, require_isolation):
    collection = ManagedMCPToolCollection(
        manager=Mock(), server_parameters=["http://fixture.invalid/mcp"],
        cancellation_scope=RunCancellationScope(), tool_timeout_seconds=2, close_timeout_seconds=1,
        require_remote_isolation=require_isolation,
    )
    collection._loop = Mock()
    submit = mocker.patch(
        "nexent.core.agents.resources.mcp.asyncio.run_coroutine_threadsafe",
        side_effect=AssertionError("session submitted"),
    )
    coroutine = Mock()
    mocker.patch.object(collection, "_ensure_and_call_coro", Mock(return_value=coroutine))
    if require_isolation:
        with pytest.raises(PermissionError, match="isolation cannot be verified"):
            collection.call_tool("http://fixture.invalid/mcp", "echo", {"isolated": True})
        submit.assert_not_called()
    else:
        with pytest.raises(AssertionError, match="session submitted"):
            collection.call_tool("http://fixture.invalid/mcp", "echo")
        submit.assert_called_once_with(coroutine, collection._loop)


@pytest.mark.asyncio
async def test_jiuwen_remote_delegate_without_isolation_proof_is_never_contacted(mocker):
    from nexent.core.agents.contracts.config import AgentConfig
    from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
    from nexent.core.agents.cores.jiuwen.errors import failure_error

    info = SimpleNamespace(
        query="Delegate a fixture task", require_remote_isolation=True,
        agent_config=AgentConfig(name="fixture", description="Fixture", model_name="fixture", tools=[]),
    )
    adapter = JiuwenAdapter(info)
    network = mocker.patch("nexent.core.agents.cores.jiuwen.a2a.invoke_native_a2a")

    async def invoke_async(invoke, *, task):
        return await invoke(task)

    handler = adapter._remote_handler(SimpleNamespace(invoke_async=invoke_async), SimpleNamespace())
    with pytest.raises(RemoteIsolationUnavailableError) as denied:
        await handler("Fixture task")
    network.assert_not_called()
    diagnostic = failure_error(denied.value, source="a2a", request_id="fixture", lang="en")
    assert diagnostic.category == "remote_isolation_unverified" and not diagnostic.retryable


def test_managed_a2a_wrapper_rejects_before_creating_the_proxy(mocker):
    from nexent.core.agents.resources.a2a import ExternalA2AAgentWrapper

    proxy = mocker.patch("nexent.core.agents.resources.a2a.ExternalA2AAgentProxy")
    info = SimpleNamespace(name="Fixture", invocation_name="fixture_remote", get_skills_description=lambda: "Fixture")
    wrapper = ExternalA2AAgentWrapper(info, require_remote_isolation=True)
    with pytest.raises(RemoteIsolationUnavailableError):
        wrapper("Fixture task")
    proxy.assert_not_called()
