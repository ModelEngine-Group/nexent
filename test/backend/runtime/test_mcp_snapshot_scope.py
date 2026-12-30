# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Check MCP registration identity across snapshot export and monitoring."""

from types import SimpleNamespace

import pytest

from agentos.protocol import PreparedConversationScope, RunModelBinding
from contracts.constants import environment
from contracts.errors.exceptions import SnapshotCompilationError
from nexent.core.agents.contracts.config import AgentConfig
from runtime.agentos.prepared import evaluation
from runtime.agentos.prepared.mcp import PreparedMCP
from tools.snapshot import compiler
from tools.snapshot.mcp import (
    LOCAL_MCP_NAME, apply_mcp_tool_description_fallback, build_mcp_tool, get_tenant_local_mcp_server, select_mcp_server,
)
from tools.snapshot.monitoring import select_run_monitoring_catalog

URL = "https://shared.invalid/mcp"


def _server(server_id, name):
    return {
        "mcp_id": server_id, "mcp_name": name, "mcp_server": URL, "enabled": True,
        "authorization_token": f"token-{name}", "custom_headers": None,
    }


@pytest.fixture
def compile_tree(mocker, monkeypatch):
    monkeypatch.setattr(environment, "JWT_SECRET", "snapshot-fixture")
    mocker.patch.object(compiler, "read_system_tool_descriptions", return_value={})
    read = mocker.patch.object(compiler, "read_mcp_execution_servers")
    rows = {}
    mocker.patch.object(compiler, "read_bound_mcp_tools", side_effect=lambda agent_id, *_: [rows[agent_id]])
    mocker.patch.object(compiler, "export_model_binding", return_value=RunModelBinding(
        model_id=1, alias="llm", revision="fixture",
    ))

    def agent(agent_id, usage):
        name = f"lookup_{agent_id}"
        rows[agent_id] = {
            "tool_instance_id": agent_id, "name": name, "class_name": name, "origin_name": name,
            "usage": usage, "description": name, "inputs": "{}", "output_type": "object",
            "params": [], "instance_params": {},
        }
        row = rows[agent_id]
        tool = apply_mcp_tool_description_fallback(build_mcp_tool(row), row)
        return AgentConfig(agent_id=agent_id, version_no=1, name=f"agent_{agent_id}", description="",
                           model_name="llm", tools=[tool])

    def compile_with(servers, child_usage="alice"):
        read.return_value = servers
        root = agent(1, "alice")
        root.worker_agents = [agent(2, child_usage)]
        scope = PreparedConversationScope(conversation_id=1, run_id="a" * 32)
        return compiler.compile_snapshot(
            root, [], "hello", [], tenant_id="tenant", conversation_id=1, language="en", prepared_conversation=scope,
        ).resource

    return compile_with


def test_unbound_same_url_does_not_change_pinned_tree(compile_tree):
    alice = _server(7, "alice")
    before = compile_tree([alice])
    after = compile_tree([_server(9, "bob"), alice])

    assert after == before
    assert [agent.tools[0].parameters["server_id"] for agent in (after, *after.subagents)] == [7, 7]
    assert "token-" not in after.model_dump_json()


def test_distinct_bound_servers_cannot_share_endpoint_across_tree(compile_tree):
    with pytest.raises(SnapshotCompilationError) as error:
        compile_tree([_server(7, "alice"), _server(9, "bob")], child_usage="bob")
    assert error.value.stage == "resource"
    assert "Ambiguous MCP endpoint" in str(error.value.__cause__)
    assert URL not in str(error.value.__cause__)


def test_unbound_registration_cannot_mask_an_ambiguous_service_name(compile_tree):
    with pytest.raises(SnapshotCompilationError) as error:
        compile_tree([_server(7, "alice"), _server(9, "alice")])
    assert isinstance(error.value.__cause__, LookupError)


def test_builtin_endpoint_stays_reserved_even_without_other_bindings(monkeypatch):
    monkeypatch.setattr(environment, "LOCAL_MCP_SERVER", "https://local.invalid")
    server = dict(_server(7, "alice"), mcp_server=get_tenant_local_mcp_server("tenant"))
    with pytest.raises(ValueError, match="Ambiguous MCP endpoint"):
        select_mcp_server([server], LOCAL_MCP_NAME, "tenant", bound_server_ids=set())


@pytest.mark.parametrize("server_id, name, kind", [(7, "alice", "remote"), (9, "bob", "container")])
def test_run_monitoring_uses_bound_registration_for_shared_endpoint(monkeypatch, server_id, name, kind):
    monkeypatch.setattr(evaluation, "OPS_MONITORING_ENABLED", True)
    records = [
        {"mcp_id": 9, "remote_mcp_server_name": "bob", "remote_mcp_server": URL, "status": True, "container_id": "c"},
        {"mcp_id": 7, "remote_mcp_server_name": "alice", "remote_mcp_server": URL, "status": True},
    ]
    catalog = select_run_monitoring_catalog(records, [URL, URL], None, set())
    mcp = PreparedMCP(SimpleNamespace(tenant_id="tenant"))
    mcp.hosts[server_id] = {"url": URL, "name": name}
    payload = SimpleNamespace(monitoring_mcp_servers=catalog)

    assert evaluation._build_run_monitoring_catalog(payload, mcp, debug=False) == [{
        "url": URL, "mcp_server_id": server_id, "mcp_server_name": name, "mcp_server_type": kind,
    }]


def test_stale_same_url_catalog_does_not_attribute_calls_to_another_id(monkeypatch):
    monkeypatch.setattr(evaluation, "OPS_MONITORING_ENABLED", True)
    mcp = PreparedMCP(SimpleNamespace(tenant_id="tenant"))
    mcp.hosts[7] = {"url": URL}
    mcp.hosts[None] = {"url": "https://local.invalid/sse"}
    builtin = {"url": mcp.hosts[None]["url"], "mcp_server_type": "builtin", "tool_types": {"search": "api_convert"}}
    payload = SimpleNamespace(monitoring_mcp_servers=[{"url": URL, "mcp_server_id": 9}, builtin])

    assert evaluation._build_run_monitoring_catalog(payload, mcp, debug=False) == [builtin]
