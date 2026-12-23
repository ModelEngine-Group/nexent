# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Known resource failure must prevent further native-loop model requests."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from nexent.consts.mcp_errors import MCPToolTimeoutError
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter


@pytest.fixture
def adapter():
    return JiuwenAdapter(SimpleNamespace(
        observer=SimpleNamespace(boundary_reached=False, lang="en"),
        agent_config=SimpleNamespace(name="terminal_guard", response_mode="chat"),
        parallel_child_mode=None,
    ))


@pytest.mark.asyncio
@pytest.mark.parametrize("has_mcp", [False, True])
async def test_healthy_model_preparation_preserves_messages_and_calls_cm_once(adapter, has_mcp):
    adapter.mcp = SimpleNamespace(terminal_error=None) if has_mcp else None
    prepared = [{"role": "user", "content": "CURRENT"}]
    adapter.context_bridge = SimpleNamespace(
        prepare_messages=AsyncMock(return_value=prepared)
    )
    source, tools = [{"role": "user", "content": "ORIGINAL"}], []
    assert await adapter._prepare_model_messages(source, tools) is prepared
    adapter.context_bridge.prepare_messages.assert_awaited_once_with(source, tools)


@pytest.mark.asyncio
async def test_artifact_preparation_does_not_inject_chat_response_rules():
    adapter = JiuwenAdapter(SimpleNamespace(
        observer=SimpleNamespace(boundary_reached=False, lang="en"),
        agent_config=SimpleNamespace(name="artifact_guard", response_mode="artifact"),
        parallel_child_mode=None,
    ))
    adapter.context_bridge = SimpleNamespace(
        prepare_messages=AsyncMock(side_effect=lambda messages, tools: messages)
    )
    source = [{"role": "user", "content": "Create the requested artifact"},
              {"role": "tool", "tool_call_id": "search",
               "content": '{"reference_mark": "[[a1]]", "url": "s3://bucket/document"}'}]

    assert await adapter._prepare_model_messages(source, []) is source
    adapter.context_bridge.prepare_messages.assert_awaited_once_with(source, [])


@pytest.mark.asyncio
async def test_recorded_mcp_failure_blocks_cm_and_preserves_the_original_error(adapter):
    error = MCPToolTimeoutError("controlled timeout")
    adapter.mcp = SimpleNamespace(terminal_error=error)
    adapter.context_bridge = SimpleNamespace(prepare_messages=AsyncMock())
    with pytest.raises(MCPToolTimeoutError) as captured:
        await adapter._prepare_model_messages([], [])
    assert captured.value is error
    adapter.context_bridge.prepare_messages.assert_not_awaited()


@pytest.mark.asyncio
async def test_mcp_failure_during_cm_blocks_the_prepared_request(adapter):
    error = MCPToolTimeoutError("controlled timeout")
    adapter.mcp = SimpleNamespace(terminal_error=None)

    async def prepare(messages, tools):
        adapter.mcp.terminal_error = error
        return [{"role": "user", "content": "prepared but must not send"}]

    adapter.context_bridge = SimpleNamespace(
        prepare_messages=AsyncMock(side_effect=prepare)
    )
    with pytest.raises(MCPToolTimeoutError) as captured:
        await adapter._prepare_model_messages([], [])
    assert captured.value is error
    adapter.context_bridge.prepare_messages.assert_awaited_once()


@pytest.mark.asyncio
async def test_cm_exception_is_preserved_without_retrying_preparation(adapter):
    error = ValueError("controlled CM failure")
    adapter.mcp = None
    adapter.context_bridge = SimpleNamespace(
        prepare_messages=AsyncMock(side_effect=error)
    )
    with pytest.raises(ValueError) as captured:
        await adapter._prepare_model_messages([], [])
    assert captured.value is error
    adapter.context_bridge.prepare_messages.assert_awaited_once()
