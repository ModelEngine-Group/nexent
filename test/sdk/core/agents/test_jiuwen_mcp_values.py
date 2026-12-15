# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Native MCP formatting must preserve valid JSON values before wire dispatch."""

import asyncio
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from openjiuwen.core.common.exception.errors import ExecutionError
from openjiuwen.core.foundation.tool.mcp.base import McpToolCard

from nexent.core.agents.cores.jiuwen.mcp import _ObservedMCPTool


def mcp_client(call_tool=None):
    return Mock(
        owner=SimpleNamespace(_require_remote_isolation=False),
        call_tool=call_tool if call_tool is not None else AsyncMock(return_value="accepted"),
    )


def make_tool():
    client = mcp_client()
    card = McpToolCard(name="preserve", server_name="fixture", input_params={
        "type": "object", "properties": {"payload": {}, "count": {"type": "integer"}},
        "required": ["payload", "count"], "additionalProperties": False,
    })
    observed = Mock(return_value=nullcontext())
    emitted = Mock()
    return _ObservedMCPTool(client, card, observed, emitted), client, observed, emitted


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [[], {}, None, False, 0, "", {
    "config": [], "empty_object": {}, "explicit_null": None,
    "nested": [[], {}, None, {"value": None}, False, 0, ""],
}])
async def test_native_mcp_preserves_empty_and_explicit_null_values(value):
    tool, client, observe, emit = make_tool()
    arguments = {"payload": deepcopy(value), "count": 2}
    original = deepcopy(arguments)
    result = await tool.invoke(arguments)
    client.call_tool.assert_awaited_once_with(tool_name="preserve", arguments=original)
    observe.assert_called_once_with("preserve", original)
    emit.assert_called_once_with(result)
    assert arguments == original


@pytest.mark.asyncio
async def test_caller_cannot_restore_lossy_value_cleanup():
    tool, client, _, _ = make_tool()
    await tool.invoke({"payload": {"config": [], "value": None}, "count": 2}, skip_none_value=True)
    assert client.call_tool.await_args.kwargs["arguments"]["payload"] == {"config": [], "value": None}


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments", [
    {"count": 2}, {"payload": [], "count": "not-an-integer"},
    {"payload": {}, "count": None}, {"payload": {}, "count": 2, "unknown": True},
])
async def test_invalid_schema_inputs_fail_before_client_dispatch(arguments):
    tool, client, _, emit = make_tool()
    with pytest.raises(ExecutionError, match="validate data with schema failed"):
        await tool.invoke(arguments)
    client.call_tool.assert_not_awaited()
    emit.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("supplied,expected", [
    ({}, {}),
    ({"style": None}, {"style": None}),
    ({"style": {}}, {"style": {}}),
    ({"style": {"texture": None}}, {"style": {"texture": None}}),
    ({"rows": [{}, {"texture": None}]}, {"rows": [{}, {"texture": None}]}),
    ({"enabled": False, "count": 0}, {"enabled": False, "count": 0}),
])
async def test_omitted_optional_values_are_not_invented(supplied, expected):
    client = mcp_client()
    item = {"type": "object", "properties": {"texture": {"type": ["string", "null"]}}}
    card = McpToolCard(name="chart", server_name="fixture", input_params={
        "type": "object", "properties": {
            "query": {"type": "string"},
            "style": {"anyOf": [item, {"type": "null"}]},
            "rows": {"type": "array", "items": item},
            "enabled": {"type": "boolean"}, "count": {"type": "integer"},
            "theme": {"type": "string", "default": "default"},
            "nullable_default": {"type": ["string", "null"], "default": None},
        }, "required": ["query"],
    })
    tool = _ObservedMCPTool(client, card, Mock(return_value=nullcontext()), None)
    arguments = {"query": "test", **deepcopy(supplied)}
    original = deepcopy(arguments)
    await tool.invoke(arguments)
    client.call_tool.assert_awaited_once_with(tool_name="chart", arguments={
        "query": "test", "theme": "default", "nullable_default": None, **expected,
    })
    assert arguments == original


@pytest.mark.asyncio
async def test_concurrent_tool_calls_keep_independent_input_presence():
    barrier = asyncio.Barrier(2)
    observed = []

    async def call_tool(tool_name, arguments):
        await barrier.wait()
        observed.append(arguments)
        return "accepted"

    card = McpToolCard(name="chart", server_name="fixture", input_params={
        "type": "object", "properties": {
            "query": {"type": "string"}, "style": {"type": ["object", "null"]},
        }, "required": ["query"],
    })
    tool = _ObservedMCPTool(mcp_client(call_tool), card, Mock(return_value=nullcontext()), None)
    await asyncio.gather(tool.invoke({"query": "omitted"}), tool.invoke({"query": "explicit", "style": None}))
    assert sorted(observed, key=lambda item: item["query"]) == [
        {"query": "explicit", "style": None}, {"query": "omitted"},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("arguments,expected", [({}, {"style": {"theme": "default"}}), ({"style": {}}, {"style": {}})])
async def test_nested_object_defaults_are_preserved_without_inventing_siblings(arguments, expected):
    client = mcp_client()
    card = McpToolCard(name="chart", server_name="fixture", input_params={
        "type": "object", "properties": {
            "style": {"type": "object", "default": {"theme": "default"}, "properties": {
                "theme": {"type": "string", "default": "default"},
                "texture": {"type": "string"},
            }},
        },
    })
    tool = _ObservedMCPTool(client, card, Mock(return_value=nullcontext()), None)
    await tool.invoke(arguments)
    client.call_tool.assert_awaited_once_with(tool_name="chart", arguments=expected)


@pytest.mark.asyncio
@pytest.mark.parametrize("keyword", ["oneOf", "anyOf"])
@pytest.mark.parametrize("mode,expected", [("a", {"mode": "a"}), ("b", {"mode": "b", "style": None})])
async def test_only_matching_union_branch_can_supply_a_default(keyword, mode, expected):
    client = mcp_client()
    schema = {
        "type": "object", "properties": {"mode": {"type": "string"}, "style": {"type": ["object", "null"]}},
        "required": ["mode"], keyword: [
            {"properties": {"mode": {"const": "a"}}},
            {"properties": {"mode": {"const": "b"}, "style": {"default": None}}},
        ],
    }
    card = McpToolCard(name="chart", server_name="fixture", input_params=schema)
    tool = _ObservedMCPTool(client, card, Mock(return_value=nullcontext()), None)
    await tool.invoke({"mode": mode})
    client.call_tool.assert_awaited_once_with(tool_name="chart", arguments=expected)


@pytest.mark.asyncio
async def test_referenced_default_null_is_not_discarded():
    client = mcp_client()
    card = McpToolCard(name="chart", server_name="fixture", input_params={
        "type": "object", "$defs": {"style": {"type": ["object", "null"], "default": None}},
        "properties": {"style": {"$ref": "#/$defs/style"}},
    })
    tool = _ObservedMCPTool(client, card, Mock(return_value=nullcontext()), None)
    await tool.invoke({})
    client.call_tool.assert_awaited_once_with(tool_name="chart", arguments={"style": None})


def test_nested_references_arrays_and_selected_branch_defaults():
    from nexent.core.agents.cores.jiuwen.mcp_arguments import MCPArgumentPresence

    schema = {"type": "object", "$defs": {
        "a": {"properties": {"kind": {"const": "a"}}},
        "b": {"properties": {"kind": {"const": "b"}, "option": {"default": None}}},
        "row": {"type": "object", "properties": {
            "kind": {"type": "string"}, "option": {"type": ["string", "null"]},
            "retained": {"type": ["string", "null"], "default": None},
        }, "required": ["kind"], "oneOf": [{"$ref": "#/$defs/a"}, {"$ref": "#/$defs/b"}]},
    }, "properties": {"rows": {"type": "array", "items": {"$ref": "#/$defs/row"}}}}
    supplied = {"rows": [{"kind": "a"}, {"kind": "b"}, {"kind": "a", "option": None}]}
    formatted = {"rows": [{"kind": "a", "option": None, "retained": None},
                          {"kind": "b", "option": None, "retained": None},
                          {"kind": "a", "option": None, "retained": None}]}
    assert MCPArgumentPresence(schema).restore(formatted, supplied) == {"rows": [
        {"kind": "a", "retained": None},
        {"kind": "b", "option": None, "retained": None},
        {"kind": "a", "option": None, "retained": None},
    ]}
