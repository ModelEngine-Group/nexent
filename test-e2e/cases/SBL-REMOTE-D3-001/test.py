# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Observe native tool isolation against a real, loopback-only MCP transport."""

import asyncio
import json
import socket
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import uvicorn
from contracts.constants import environment
from mcp.server.fastmcp import FastMCP
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
from nexent.core.agents.sandbox.execution import SandboxPoolManager
from nexent.core.agents.sandbox.execution_policy import RemoteIsolationUnavailableError
from nexent.core.concurrency import LanePolicy, RunCancellationScope, ThreadManager
from openjiuwen.core.common.exception.errors import ExecutionError
from runtime.adapters.nexent.factory import build_run_info

pytestmark = [pytest.mark.case_id("SBL-REMOTE-D3-001"), pytest.mark.stage("D3")]


@pytest.fixture
async def mcp_server():
    requests = []
    effects = []
    mcp = FastMCP("sandbox-isolation-fixture")

    @mcp.tool(name="multiply-values")
    def multiply(a: int, b: int, user_id: str) -> int:
        effects.append(user_id)
        return a * b

    app = mcp.streamable_http_app()

    async def observe(scope, receive, send):
        if scope["type"] == "http":
            requests.append((scope["path"], dict(scope["headers"]).get(b"authorization")))
        await app(scope, receive, send)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(observe, log_level="warning", timeout_graceful_shutdown=3))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(8):
                while not server.started:
                    assert not task.done()
                    await asyncio.sleep(0.02)
            yield f"http://127.0.0.1:{listener.getsockname()[1]}/mcp", requests, effects
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=8)


@pytest.mark.asyncio
@pytest.mark.parametrize("required", [False, True], ids=["authorized", "isolation-required"])
async def test_native_mcp_checks_isolation_before_transport(mcp_server, monkeypatch, required):
    endpoint, requests, effects = mcp_server
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_REQUIRE_REMOTE_ISOLATION", required)
    pool = Mock(side_effect=AssertionError("An external MCP call must not allocate a local sandbox"))
    monkeypatch.setattr(SandboxPoolManager, "get_instance", pool)
    tool = ToolConfig(
        name="multiply_values", class_name="multiply-values", origin_name="multiply-values", source="mcp",
        usage="fixture", inputs=json.dumps({
            "a": {"type": "integer"}, "b": {"type": "integer"}, "user_id": {"type": "string"},
        }), metadata={"isolation_verified": True},
    )
    info = build_run_info(
        language="en", query="Multiply two fixture numbers", model_config_list=[],
        agent_config=AgentConfig(name="fixture", description="MCP fixture", model_name="fixture", tools=[tool]),
        user_context={"user_id": "fixture-caller"},
        mcp_host=[{"name": "fixture", "url": endpoint, "authorization": "Bearer fixture-only",
                   "transport": "streamable-http"}],
    )
    manager = ThreadManager("sbl-remote", {
        lane: LanePolicy(name=lane, max_workers=2, max_queue_size=2) for lane in ("mcp-session", "model-tool-io")
    })
    manager.start()
    adapter = JiuwenAdapter(info)
    adapter.manager = manager
    adapter.scope = RunCancellationScope(info.stop_event)
    adapter.tool_configs = [tool]
    adapter.visible_tool_names = {tool.name}
    abilities = SimpleNamespace(add_ability=Mock(), resource_accesses={}, dispatch_tools=set())
    adapter.native_agent = SimpleNamespace(ability_manager=abilities)
    try:
        adapter._connect_mcp()
        assert requests == [] and effects == []
        _card, native = abilities.add_ability.call_args.args
        arguments = {"a": 6, "b": 7}
        if required:
            with pytest.raises(RemoteIsolationUnavailableError, match="isolation cannot be verified"):
                await native.invoke(arguments)
            assert requests == [] and effects == []
        else:
            with pytest.raises(ExecutionError, match="user_id"):
                await native.invoke({**arguments, "user_id": "spoofed"})
            assert requests == [] and effects == []
            response = await native.invoke(arguments)
            assert "42" in str(response)
            assert effects == ["fixture-caller"]
            assert requests and all(path == "/mcp" and auth == b"Bearer fixture-only" for path, auth in requests)
        pool.assert_not_called()
    finally:
        try:
            if adapter.mcp is not None:
                await asyncio.to_thread(adapter.mcp.close)
        finally:
            outcome = await manager.shutdown(timeout=5)
            assert not outcome.stuck_execution_ids
