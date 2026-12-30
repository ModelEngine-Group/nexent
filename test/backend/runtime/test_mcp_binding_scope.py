# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Scope MCP endpoint conflicts to the bindings of a single Agent tree."""

from types import SimpleNamespace

import pytest

from agentos.protocol import AgentResource, SkillExecutionBinding, ToolBinding
from contracts.constants import environment
from runtime.agentos.prepared import mcp
from tools.snapshot.mcp import build_mcp_tool, mcp_binding_identity, mcp_execution_revision
from web.server import mcp_snapshot_headers

TENANT = "tenant-a"
URL = "https://fixture.invalid/mcp"


@pytest.fixture
def resource(mocker, monkeypatch):
    monkeypatch.setattr(environment, "JWT_SECRET", "fixture-signing-key")
    servers = {
        key: {
            "mcp_id": key, "mcp_name": name, "mcp_server": URL, "enabled": True,
            "authorization_token": f"token-{name}", "custom_headers": {"X-Account": name},
        }
        for key, name in [(7, "alice"), (9, "bob")]
    }
    for module in (mcp, mcp_snapshot_headers):
        mocker.patch.object(module, "read_mcp_execution_servers", return_value=list(servers.values()))
    mocker.patch.object(
        mcp_snapshot_headers, "search_agent_info_by_agent_id", return_value={"allow_mcp_header_passthrough": True},
    )
    direct = mocker.patch.object(mcp, "read_bound_mcp_tools")
    derived = mocker.patch.object(mcp, "read_skill_derived_mcp_tools")

    def build(server_id, *, skill=False):
        server = servers[server_id]
        name = "describe" if skill else "search"
        agent_id = 2 if skill else 1
        row = {
            "name": name, "class_name": name, "origin_name": name, "usage": server["mcp_name"],
            "description": name, "inputs": None, "output_type": "object", "params": [], "instance_params": {},
        }
        if skill:
            row.update(tool_id=15, skill_instance_ids=[30])
            derived.return_value = [row]
        else:
            row.update(tool_instance_id=11)
            direct.return_value = [row]
        host = {
            "url": URL, "transport": "streamable-http",
            "headers": {"Authorization": server["authorization_token"], **server["custom_headers"]},
        }
        revision = mcp_execution_revision(
            TENANT, agent_id, 1, mcp_binding_identity(row), build_mcp_tool(row), name, server_id, host,
        )
        identity = {"tool_id": 15} if skill else {"instance_id": 11}
        binding = ToolBinding(
            tool_id="mcp", version="2" if skill else "1",
            parameters={**identity, "tool_name": name, "server_id": server_id, "revision": revision},
        )
        return AgentResource(
            agent_id=agent_id, version_no=1, name=f"agent-{agent_id}", description="", prompt_templates={},
            tools=[binding], skill_refs=[SkillExecutionBinding(instance_id=30, revision="a" * 64)] if skill else [],
        )

    return build


@pytest.mark.parametrize(("server_id", "account"), [(7, "alice"), (9, "bob")])
def test_materialize_uses_only_bound_credentials_for_shared_url(resource, server_id, account):
    prepared = mcp.PreparedMCP(SimpleNamespace(tenant_id=TENANT))
    root = resource(server_id)
    root.subagents.append(resource(server_id, skill=True))

    prepared.materialize(root)
    prepared.materialize(root.subagents[0])

    assert set(prepared.hosts) == {server_id}
    host = prepared.hosts[server_id]
    assert host["name"] == account
    assert host["headers"] == {"Authorization": f"token-{account}", "X-Account": account}
    assert host["allowed_tools"] == {"search": "search", "describe": "describe"}


def test_materialize_rejects_child_skill_bound_to_another_id_at_same_url(resource):
    prepared = mcp.PreparedMCP(SimpleNamespace(tenant_id=TENANT))
    root = resource(7)
    root.subagents.append(resource(9, skill=True))
    prepared.materialize(root)

    with pytest.raises(ValueError, match="Ambiguous MCP endpoint") as error:
        prepared.materialize(root.subagents[0])
    assert URL not in str(error.value)
    assert set(prepared.hosts) == {7}


def test_header_preflight_accepts_one_bound_id_despite_unrelated_registration(resource):
    root = resource(9)
    root.subagents.append(resource(9, skill=True))
    metadata = {"_mcp_headers_by_server": {URL: {"X-Trace-ID": "trace"}}}

    result = mcp_snapshot_headers.prepare_bound_mcp_header_metadata(metadata, root, TENANT)

    assert result == {"_mcp_headers_by_server": {URL: {"x-trace-id": "trace"}}}


def test_header_preflight_rejects_ambiguous_route_across_parent_and_child(resource):
    root = resource(7)
    root.subagents.append(resource(9, skill=True))
    metadata = {"_mcp_headers_by_server": {URL: {"X-Trace-ID": "trace"}}}

    with pytest.raises(ValueError, match="Ambiguous MCP endpoint"):
        mcp_snapshot_headers.prepare_bound_mcp_header_metadata(metadata, root, TENANT)
