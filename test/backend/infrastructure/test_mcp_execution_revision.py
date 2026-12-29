# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Versioned binding-identity projections keep stored MCP revisions valid.

V1 must reproduce the pre-projection legacy formula byte for byte — that
equivalence is what lets bindings frozen before the projection upgrade keep
verifying (upgrade compatibility). V2 adds origin_name coverage and signs a
credential-free host signature, so rotating an MCP server token stops
invalidating every published binding. The AgentOS binding contract gains no
JSON key at all: RunSpecModel rejects extra fields, so an unchanged shape
keeps rollback safe.
"""

import hmac
import json
import logging
from types import SimpleNamespace

import pytest
from agentos.protocol import MCPExecutionBinding, SkillDerivedMCPBinding, ToolBinding
from fastapi import HTTPException
from nexent.core.agents.contracts.config import ToolConfig

from tools.snapshot import mcp as mcp_execution
from tools.snapshot.mcp import build_mcp_tool, mcp_execution_revision

ROW = {
    "tool_instance_id": 11,
    "class_name": "lookup_places",
    "name": "lookup_places",
    "description": "Look up places",
    "inputs": '{"query": {"type": "string"}}',
    "output_type": "object",
    "params": [{"name": "limit", "default": 5}],
    "instance_params": {"limit": 10},
    "usage": "fixture-server",
    "origin_name": "lookup-places",
}

SERVER_RECORD = {
    "mcp_id": 9,
    "mcp_name": "fixture-server",
    "mcp_server": "http://fixture/mcp",
    "enabled": True,
    "authorization_token": "runtime-mcp-token",
    "custom_headers": None,
}

HOST = {
    "url": "http://fixture/mcp",
    "transport": "streamable-http",
    "headers": {"Authorization": "runtime-mcp-token"},
}


@pytest.fixture(autouse=True)
def signing_key(monkeypatch):
    monkeypatch.setattr(mcp_execution.environment, "JWT_SECRET", "fixture-revision-key")


def _revision(projection: str, *, origin_name: str = "lookup-places", host: dict = HOST) -> str:
    return mcp_execution_revision(
        "tenant-7", 5, 3, 11, build_mcp_tool(ROW), origin_name, 9, host, projection=projection,
    )


def _legacy_oracle() -> str:
    """Hand-written replica of the pre-projection formula (no model_dump).

    Independent of the production code path: the dict below is written out
    key by key, so this pins "v1 rule == legacy formula" instead of
    restating the implementation.
    """
    legacy_dump = {
        "class_name": "lookup_places",
        "name": "lookup_places",
        "description": "Look up places",
        "description_zh": None,
        "inputs": '{"query": {"type": "string"}}',
        "output_type": "object",
        "params": {"limit": 10},
        "source": "mcp",
        "usage": "fixture-server",
        "metadata": None,
        "labels": None,
    }
    values = ["tenant-7", 5, 3, 11, legacy_dump, "lookup-places", 9, HOST]
    payload = json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    key = hmac.digest(b"fixture-revision-key", b"nexent/agentos/mcp-execution/v1", "sha256")
    return hmac.digest(key, payload, "sha256").hex()


def test_v1_projection_reproduces_legacy_formula_byte_for_byte():
    """The whole compatibility window rests on this equivalence."""
    assert _revision("v1") == _legacy_oracle()


def test_v2_signs_under_a_disjoint_domain_with_credential_free_host():
    v2, v1 = _revision("v2"), _revision("v1")
    assert v2 != v1
    # Token rotation: v2 revisions stay valid, legacy revisions do not.
    rotated = {**HOST, "headers": {**HOST["headers"], "Authorization": "rotated-mcp-token"}}
    assert _revision("v2", host=rotated) == v2
    assert _revision("v1", host=rotated) != v1
    # Custom routing headers remain signed under v2.
    rerouted = {**HOST, "headers": {"Authorization": "runtime-mcp-token", "X-Custom": "other-route"}}
    assert _revision("v2", host=rerouted) != v2


def test_origin_name_drift_breaks_both_projections():
    """origin_name is a dedicated element in every rule; the v1 window is
    not blind to it — it only inherits the legacy token-rotation 409."""
    for projection in ("v1", "v2"):
        assert _revision(projection, origin_name="renamed-places") != _revision(projection)


def test_unknown_projection_is_rejected():
    with pytest.raises(ValueError, match="Unknown binding revision projection"):
        _revision("v0")


def test_binding_contract_fields_unchanged():
    """The compatibility fix adds no binding JSON keys (rollback-safe)."""
    assert set(MCPExecutionBinding.model_fields) == {
        "tool_name", "server_id", "revision", "argument_overrides", "instance_id",
    }
    assert set(SkillDerivedMCPBinding.model_fields) == {
        "tool_name", "server_id", "revision", "argument_overrides", "tool_id",
    }


def test_projections_cover_declared_model_fields():
    """A model field outside the projection is a deliberate decision.

    Adding a ToolConfig field without bumping the projection fails here,
    forcing the identity-coverage question to be answered explicitly.
    """
    fields = set(ToolConfig.model_fields)
    assert mcp_execution.IDENTITY_PROJECTION_V1 < fields
    assert mcp_execution.IDENTITY_PROJECTION_V2 == fields


def _resource(*parameters: dict) -> SimpleNamespace:
    return SimpleNamespace(
        agent_id=5,
        version_no=3,
        skill_refs=[],
        workbench_skill_refs=[],
        tools=[
            ToolBinding(tool_id="mcp", version="1", parameters=binding)
            for binding in parameters
        ],
    )


@pytest.fixture
def prepared_mcp(mocker):
    from runtime.agentos.prepared.mcp import PreparedMCP

    mocker.patch("runtime.agentos.prepared.mcp.read_bound_mcp_tools", return_value=[dict(ROW)])
    mocker.patch("runtime.agentos.prepared.mcp.read_mcp_execution_servers", return_value=[dict(SERVER_RECORD)])
    return PreparedMCP(SimpleNamespace(tenant_id="tenant-7"))


def test_materialize_accepts_legacy_v1_binding_and_warns(prepared_mcp, caplog):
    """A binding frozen before the projection upgrade keeps running."""
    binding = {
        "instance_id": 11, "tool_name": "lookup_places", "server_id": 9, "revision": _revision("v1"),
    }
    with caplog.at_level(logging.WARNING, logger="runtime.agentos.prepared.mcp"):
        tools = prepared_mcp.materialize(_resource(binding))
    assert [tool.name for tool in tools] == ["lookup_places"]
    assert any("mcp_binding_legacy_projection" in record.getMessage() for record in caplog.records)


def test_materialize_accepts_v2_binding_without_legacy_warning(prepared_mcp, caplog):
    binding = {
        "instance_id": 11, "tool_name": "lookup_places", "server_id": 9, "revision": _revision("v2"),
    }
    with caplog.at_level(logging.WARNING, logger="runtime.agentos.prepared.mcp"):
        tools = prepared_mcp.materialize(_resource(binding))
    assert [tool.name for tool in tools] == ["lookup_places"]
    assert not any("mcp_binding_legacy_projection" in record.getMessage() for record in caplog.records)


def test_materialize_survives_token_rotation_for_v2_binding(prepared_mcp):
    """Credential rotation no longer bricks v2-bound agents (review follow-up)."""
    binding = {
        "instance_id": 11, "tool_name": "lookup_places", "server_id": 9, "revision": _revision("v2"),
    }
    rotated = {**SERVER_RECORD, "authorization_token": "rotated-mcp-token"}
    prepared_mcp._servers = [rotated]
    tools = prepared_mcp.materialize(_resource(binding))
    assert [tool.name for tool in tools] == ["lookup_places"]


def test_materialize_keeps_legacy_rotation_409_for_v1_binding(prepared_mcp):
    """Legacy bindings still pin credentials — unchanged window behavior."""
    binding = {
        "instance_id": 11, "tool_name": "lookup_places", "server_id": 9, "revision": _revision("v1"),
    }
    rotated = {**SERVER_RECORD, "authorization_token": "rotated-mcp-token"}
    prepared_mcp._servers = [rotated]
    with pytest.raises(HTTPException) as rejected:
        prepared_mcp.materialize(_resource(binding))
    assert rejected.value.status_code == 409
    assert rejected.value.detail == {"code": "AGENTOS_MCP_REVISION_MISMATCH"}


def test_materialize_rejects_binding_matching_no_projection(prepared_mcp):
    binding = {
        "instance_id": 11, "tool_name": "lookup_places", "server_id": 9, "revision": "0" * 64,
    }
    with pytest.raises(HTTPException) as rejected:
        prepared_mcp.materialize(_resource(binding))
    assert rejected.value.status_code == 409
    assert rejected.value.detail == {"code": "AGENTOS_MCP_REVISION_MISMATCH"}


def test_export_mcp_binding_keeps_same_url_servers_distinct():
    from tools.snapshot.compiler import _export_mcp_binding

    second_row = {
        **ROW,
        "tool_instance_id": 12,
        "class_name": "lookup_cases",
        "name": "lookup_cases",
        "usage": "fixture-server-b",
        "origin_name": "lookup-cases",
    }
    second_server = {
        **SERVER_RECORD,
        "mcp_id": 10,
        "mcp_name": "fixture-server-b",
        "authorization_token": "other-runtime-token",
    }
    candidates = [dict(ROW), second_row]
    servers = [dict(SERVER_RECORD), second_server]
    agent = SimpleNamespace(agent_id=5, version_no=3)
    tool_servers = {}

    first = _export_mcp_binding(
        build_mcp_tool(ROW), candidates, servers, agent, "tenant-7", tool_servers,
    )
    second = _export_mcp_binding(
        build_mcp_tool(second_row), candidates, servers, agent, "tenant-7", tool_servers,
    )

    assert first.parameters["server_id"] == 9
    assert second.parameters["server_id"] == 10
    assert first.parameters["revision"] != second.parameters["revision"]
    assert tool_servers == {
        "lookup_places": (9, "lookup-places"),
        "lookup_cases": (10, "lookup-cases"),
    }


def test_materialize_allows_distinct_servers_with_shared_url(prepared_mcp, mocker):
    second_row = {
        **ROW,
        "tool_instance_id": 12,
        "class_name": "lookup_cases",
        "name": "lookup_cases",
        "usage": "fixture-server-b",
        "origin_name": "lookup-cases",
    }
    second_record = {
        **SERVER_RECORD,
        "mcp_id": 10,
        "mcp_name": "fixture-server-b",
        "authorization_token": "other-runtime-token",
        "custom_headers": {"X-Route": "second"},
    }
    second_host = {
        "url": SERVER_RECORD["mcp_server"],
        "transport": "streamable-http",
        "headers": {"Authorization": "other-runtime-token", "X-Route": "second"},
    }
    second_revision = mcp_execution_revision(
        "tenant-7", 5, 3, 12, build_mcp_tool(second_row), "lookup-cases", 10,
        second_host, projection="v2",
    )
    prepared_mcp._servers = [dict(SERVER_RECORD), second_record]
    mocker.patch(
        "runtime.agentos.prepared.mcp.read_bound_mcp_tools",
        return_value=[dict(ROW), second_row],
    )

    tools = prepared_mcp.materialize(_resource(
        {
            "instance_id": 11, "tool_name": "lookup_places", "server_id": 9,
            "revision": _revision("v2"),
        },
        {
            "instance_id": 12, "tool_name": "lookup_cases", "server_id": 10,
            "revision": second_revision,
        },
    ))

    assert [tool.name for tool in tools] == ["lookup_places", "lookup_cases"]
    assert [tool.usage for tool in tools] == ["fixture-server", "fixture-server-b"]
    assert set(prepared_mcp.hosts) == {9, 10}
    assert prepared_mcp.hosts[9]["url"] == prepared_mcp.hosts[10]["url"] == SERVER_RECORD["mcp_server"]
    assert prepared_mcp.hosts[9]["headers"] == HOST["headers"]
    assert prepared_mcp.hosts[10]["headers"] == second_host["headers"]
    assert prepared_mcp.hosts[9]["name"] == "fixture-server"
    assert prepared_mcp.hosts[10]["name"] == "fixture-server-b"
    assert prepared_mcp.hosts[9]["allowed_tools"] == {"lookup-places": "lookup_places"}
    assert prepared_mcp.hosts[10]["allowed_tools"] == {"lookup-cases": "lookup_cases"}
