# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""MCP tool discovery must survive schemas that reference ``$defs``.

``jsonref.replace_refs`` returns lazy proxy objects by default; serializing
them with ``json.dumps`` raises TypeError, which used to fail the whole tool
list/refresh for any server exposing ``$ref`` parameters (503 on sync).
"""

import json

import mcp.types
import pytest
from management.services.tool.discovery import get_tool_from_remote_mcp_server

from test.backend.configuration.helpers import system_config_snapshot

# A schema with a shared ``$defs`` entry referenced from two parameters.
REF_SCHEMA = {
    "type": "object",
    "$defs": {
        "Location": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
        }
    },
    "properties": {
        "origin": {"$ref": "#/$defs/Location"},
        "destination": {"$ref": "#/$defs/Location"},
        "query": {"type": "string"},
    },
    "required": ["origin"],
}


class _RefToolClient:
    """Stand-in for the fastmcp client that yields one $ref-carrying tool."""

    def __init__(self, *_args, **_kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc_info):
        return False

    async def list_tools(self):
        return [mcp.types.Tool(name="lookup_places", description="", inputSchema=REF_SCHEMA)]


@pytest.fixture
def ref_client(monkeypatch):
    from management.services.tool import discovery

    monkeypatch.setattr(discovery, "Client", _RefToolClient)
    monkeypatch.setattr(
        discovery,
        "get_config_snapshot",
        lambda: system_config_snapshot(MCP_REQUEST_TIMEOUT_SECONDS=5, RUNTIME_MCP_TOOL_TIMEOUT_SECONDS=10),
    )
    return _RefToolClient


@pytest.mark.asyncio
async def test_ref_parameters_resolve_to_plain_json_inputs(ref_client):
    tools = await get_tool_from_remote_mcp_server(
        mcp_server_name="fixture-server",
        remote_mcp_server="http://fixture/mcp",
        authorization_token=None,
        custom_headers=None,
        ssl_verify=True,
    )
    assert len(tools) == 1
    info = tools[0]
    assert info.origin_name == "lookup_places"
    assert info.usage == "fixture-server"
    # The cached inputs are valid JSON with the references expanded: the
    # eager-era proxies raised TypeError here and failed the whole sync.
    inputs = json.loads(info.inputs)
    assert inputs["origin"]["type"] == "object"
    assert inputs["origin"]["properties"]["city"]["type"] == "string"
    assert inputs["destination"]["properties"] == inputs["origin"]["properties"]
    assert inputs["query"]["type"] == "string"
    # Serialization defaults are still applied to parameters without them.
    assert inputs["query"]["description"] == "see tool description"
