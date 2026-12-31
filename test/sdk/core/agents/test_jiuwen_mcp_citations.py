# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Native MCP tools must feed retrieval results through the shared citation pipeline."""

import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from openjiuwen.core.foundation.tool.mcp.base import McpToolCard, McpToolResult

from nexent.core.agents.cores.jiuwen import mcp as jiuwen_mcp
from nexent.core.agents.cores.jiuwen.mcp import _ObservedMCPTool
from nexent.core.utils.observer import MessageObserver

# Retrieval payload shaped like data-platform RAG chunks observed in production.
RETRIEVAL_PAYLOAD = {
    "code": 200,
    "total": 2,
    "results": [
        {
            "chunk_id": "chunk-1",
            "knowledge_doc_id": "doc-1",
            "chunk_text": "A800 servers ship the Omni runtime with default fabric settings.",
            "document_name": "Omni deployment guide",
            "score": 0.92,
            "source": "kb",
            "url": "http://docs.example.com/omni/a800",
        },
        {
            "chunk_id": "chunk-2",
            "knowledge_doc_id": "doc-1",
            "chunk_text": "Fabric settings can be tuned per node group in the Omni console.",
            "document_name": "Omni deployment guide",
            "score": 0.88,
            "source": "kb",
            "url": "http://docs.example.com/omni/fabric",
        },
    ],
}

# Structured tool output that is not retrieval-shaped must stay untouched.
NON_RETRIEVAL_PAYLOAD = {"status": "ok", "installed": ["alpha", "beta"], "note": "plain listing"}


def make_tool(observer=None, raw_result=None):
    client = Mock(
        owner=SimpleNamespace(_require_remote_isolation=False), call_tool=AsyncMock(return_value=raw_result),
    )
    card = McpToolCard(name="datacenter_search", server_name="fixture", input_params={
        "type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"],
    })
    observed = Mock(return_value=nullcontext())
    emitted = Mock()
    return _ObservedMCPTool(client, card, observed, emitted, observer=observer), client, observed, emitted


def search_content_events(observer):
    return [
        json.loads(message)
        for message in observer.get_cached_message()
        if json.loads(message).get("type") == "search_content"
    ]


@pytest.mark.asyncio
async def test_retrieval_result_is_annotated_and_reported():
    observer = MessageObserver()
    tool, _, _, emitted = make_tool(observer=observer, raw_result=json.dumps(RETRIEVAL_PAYLOAD))

    result = await tool.invoke({"query": "a800 omni"})

    assert isinstance(result, dict) and "result" in result
    annotated = json.loads(result["result"])
    assert [item["index"] for item in annotated] == ["q1", "q2"]
    assert annotated[0]["reference_mark"] == "[[q1]]"
    # Fields outside the unified citation shape stay visible to the model.
    assert annotated[0]["chunk_id"] == "chunk-1"
    events = search_content_events(observer)
    assert len(events) == 1
    ui_results = json.loads(events[0]["content"])
    assert [item["cite_index"] for item in ui_results] == [1, 2]
    assert all(item["tool_sign"] == "q" for item in ui_results)
    # The emitted result carries the annotated payload, not the raw text.
    emitted.assert_called_once_with(result)


@pytest.mark.asyncio
async def test_non_retrieval_result_passes_through():
    observer = MessageObserver()
    raw = json.dumps(NON_RETRIEVAL_PAYLOAD)
    tool, _, _, emitted = make_tool(observer=observer, raw_result=raw)

    result = await tool.invoke({"query": "list tools"})

    assert result == {"result": raw}
    assert search_content_events(observer) == []
    emitted.assert_called_once_with(result)


@pytest.mark.asyncio
async def test_annotation_failure_never_breaks_the_tool_call(monkeypatch):
    observer = MessageObserver()
    raw = json.dumps(RETRIEVAL_PAYLOAD)
    tool, client, _, emitted = make_tool(observer=observer, raw_result=raw)

    def explode(payload, observer_, tool_name):
        raise RuntimeError("annotation exploded")

    monkeypatch.setattr(jiuwen_mcp, "annotate_mcp_search_results", explode)

    result = await tool.invoke({"query": "a800 omni"})

    # The original transport payload survives the annotation failure.
    assert result == {"result": raw}
    client.call_tool.assert_awaited_once()
    emitted.assert_called_once_with(result)


@pytest.mark.asyncio
async def test_without_observer_retrieval_result_passes_through():
    raw = json.dumps(RETRIEVAL_PAYLOAD)
    tool, _, _, emitted = make_tool(observer=None, raw_result=raw)

    result = await tool.invoke({"query": "a800 omni"})

    assert result == {"result": raw}
    emitted.assert_called_once_with(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("raw_result", [
    {"logs": ["structured", "output"]},
    None,
    "",
    "   ",
    McpToolResult(data={"content": "multimodal screenshot text"}),
])
async def test_non_text_payloads_bypass_annotation(raw_result):
    observer = MessageObserver()
    tool, _, _, emitted = make_tool(observer=observer, raw_result=raw_result)

    result = await tool.invoke({"query": "edge"})

    if isinstance(raw_result, McpToolResult):
        assert result is raw_result
    else:
        assert result == {"result": raw_result}
    assert search_content_events(observer) == []
    emitted.assert_called_once_with(result)
