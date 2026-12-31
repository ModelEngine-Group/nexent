# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise MCP registration isolation through signed AgentOS conversation runs."""

from functools import partial
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from agentos.errors import RuntimeUpstreamError
from agentos.protocol import AgentRunReference, PreparedConversationScope, RunModelBinding
from contracts.constants import environment
from contracts.errors.exceptions import SnapshotCompilationError
from contracts.system.settings_catalog import DEFAULT_CATALOG
from nexent.core.agents.contracts.config import AgentConfig, ModelConfig
from nexent.monitor.mcp_fact import resolve_mcp_server_identity
from nexent.monitor.monitoring import agent_monitoring_context
from runtime.agentos.middleware import AgentOSMiddleware
from runtime.agentos.prepared import evaluation, mcp, run
from shared.candidate_web import serve
from tools.snapshot import compiler
from tools.snapshot.mcp import apply_mcp_tool_description_fallback, build_mcp_tool
from tools.snapshot.monitoring import select_run_monitoring_catalog
from web.agentos_client import AgentOSClient


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-MCP-BINDING-D3-001")
@pytest.mark.parametrize("unbound_first", [True, False])
@pytest.mark.asyncio
async def test_signed_mcp_registration_isolation(monkeypatch, tmp_path, unbound_first):
    url = "https://mcp.invalid/tools"
    servers = [
        {"mcp_id": key, "mcp_name": name, "mcp_server": url, "enabled": True,
         "authorization_token": f"credential-{name}", "custom_headers": {"X-Account": name}}
        for key, name in [(22, "bob"), (11, "alice")]
    ]
    if not unbound_first:
        servers.reverse()
    rows = {}
    monkeypatch.setattr(compiler, "read_system_tool_descriptions", lambda tenant: {})
    for module in (compiler, mcp):
        monkeypatch.setattr(module, "read_mcp_execution_servers", lambda tenant: servers)
        monkeypatch.setattr(module, "read_bound_mcp_tools", lambda agent_id, *_: [rows[agent_id]])
    monkeypatch.setattr(environment, "JWT_SECRET", "mock-signed-mcp-binding")
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_DEFAULT_LEVEL", "local")
    monkeypatch.setattr(evaluation, "AGENT_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(evaluation, "OPS_MONITORING_ENABLED", True)
    config = DEFAULT_CATALOG.build_snapshot(DEFAULT_CATALOG.defaults)
    monkeypatch.setattr(evaluation, "get_config_snapshot", lambda: config)
    monkeypatch.setattr(compiler, "export_model_binding", lambda *a, **kw: RunModelBinding(
        alias="mock", model_id=1, revision="mock",
    ))
    monkeypatch.setattr(evaluation, "_materialize_model", lambda *_: ModelConfig(
        cite_name="mock", model_name="mock", api_key="", url="https://model.invalid",
    ))

    def agent(agent_id, service):
        name = f"lookup_{agent_id}"
        rows[agent_id] = {
            "name": name, "class_name": name, "origin_name": name, "usage": service, "tool_instance_id": agent_id,
            "description": name, "inputs": "{}", "output_type": "object", "params": [], "instance_params": {},
        }
        row = rows[agent_id]
        tool = apply_mcp_tool_description_fallback(build_mcp_tool(row), row)
        return AgentConfig(agent_id=agent_id, version_no=1, name=f"agent_{agent_id}", description=name,
                           model_name="mock", tools=[tool])

    reference = AgentRunReference(conversation_id=7, run_id=uuid4().hex)

    def prepare(child_service):
        root = agent(1, "alice")
        root.worker_agents = [agent(2, child_service)]
        return compiler.compile_snapshot(
            root, [], "test", [], tenant_id="tenant", conversation_id=7, language="en",
            prepared_conversation=PreparedConversationScope(**reference.model_dump()),
        )

    snapshot = prepare("alice")
    snapshot.monitoring_mcp_servers = select_run_monitoring_catalog([
        {"mcp_id": row["mcp_id"], "remote_mcp_server_name": row["mcp_name"],
         "remote_mcp_server": url, "status": True} for row in servers
    ], [url], None, set())
    assert "credential-" not in snapshot.model_dump_json()
    nodes = [snapshot.resource, *snapshot.resource.subagents]
    assert [node.tools[0].parameters["server_id"] for node in nodes] == [11, 11]
    delivered = []

    async def execute(payload, actor):
        info = evaluation.prepare_run_snapshot(payload, actor)
        try:
            delivered.append(info.mcp_host)
            context = {"tenant_id": actor.tenant_id, "monitoring_mcp_servers": info.monitoring_mcp_servers}
            with agent_monitoring_context(context):
                assert resolve_mcp_server_identity(url) == {
                    "mcp_server_id": 11, "mcp_server_name": "alice", "mcp_server_type": "remote",
                }
            return reference
        finally:
            evaluation.discard_prepared_workspace(info)

    monkeypatch.setattr(run, "start_prepared_run", execute)
    app = FastAPI(root_path="/api")
    app.add_middleware(AgentOSMiddleware)
    app.include_router(run.create_prepared_run_router())
    with serve(app) as port:
        client = AgentOSClient(f"http://127.0.0.1:{port}", partial(httpx.AsyncClient, trust_env=False))
        assert await client.start_prepared_run(snapshot, "alice", "tenant") == reference
        (host,), = delivered
        assert (host["name"], host["url"]) == ("alice", url)
        assert host["headers"] == {"Authorization": "credential-alice", "X-Account": "alice"}
        assert host["allowed_tools"] == {"lookup_1": "lookup_1", "lookup_2": "lookup_2"}
        snapshot.resource.subagents[0].tools[0].parameters["server_id"] = 22
        with pytest.raises(RuntimeUpstreamError) as stale:
            await client.start_prepared_run(snapshot, "alice", "tenant")
        assert stale.value.status_code == 409 and b"AGENTOS_MCP_REVISION_MISMATCH" in stale.value.content
        with pytest.raises(SnapshotCompilationError) as conflict:
            prepare("bob")
        assert conflict.value.stage == "resource" and "Ambiguous MCP endpoint" in str(conflict.value.__cause__)
        assert len(delivered) == 1
