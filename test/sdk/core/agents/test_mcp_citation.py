# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for MCP retrieval tool citation annotation."""

import asyncio
import json
import logging
import sys
from pathlib import Path
from threading import Event
from types import SimpleNamespace

TEST_ROOT = Path(__file__).resolve().parents[3]
PROJECT_ROOT = TEST_ROOT.parent
for _path in (str(PROJECT_ROOT), str(TEST_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

# Import the real dependency-free modules through the installed package before
# the mocked agent harness so the annotation logic keeps the genuine observer
# and tool-sign implementations (the bare "sdk" name resolves to test/sdk here).
from nexent.core.agents.mcp_citation import (
    _looks_like_retrieval_result,
    annotate_mcp_search_results,
    wrap_mcp_tool_with_citation,
)
from nexent.core.utils.observer import (
    MessageObserver as RealMessageObserver,
    ProcessType as RealProcessType,
)

# Harness providing NexentAgent/ToolConfig with mocked heavy dependencies.
from test.sdk.core.agents.test_nexent_agent import MessageObserver, NexentAgent, ToolConfig


RAG_RESULTS = [
    {
        "title": "Deployment guide",
        "url": "https://wiki.example.com/deploy",
        "content": "Deploy the service with docker compose and check the health endpoint.",
        "publish_date": "2026-01-02",
        "similarity": 0.92,
    },
    {
        "title": "Troubleshooting handbook",
        "url": "https://wiki.example.com/troubleshoot",
        "content": "Common failures include port conflicts and expired credentials.",
        "publish_date": "2026-02-03",
        "similarity": 0.81,
    },
]


class _RecordingObserver:
    """Observer double recording reserved citations and reported messages."""

    def __init__(self):
        self.citations = {}
        self.messages = []

    def reserve_citations(self, tool_sign, count):
        start = self.citations.get(tool_sign, 1)
        self.citations[tool_sign] = start + count
        return start

    def add_message(self, agent_name, process_type, content, **kwargs):
        self.messages.append((agent_name, process_type, content))


def _make_tool(result_text):
    return SimpleNamespace(name="rag_search", forward=lambda query: result_text)


# ---------------------------------------------------------------------------
# Detection: which payloads are annotated vs passed through
# ---------------------------------------------------------------------------

def test_annotates_single_result_object():
    observer = _RecordingObserver()
    single = {"title": "Doc", "content": "A long enough document chunk for detection."}
    result = annotate_mcp_search_results(json.dumps(single), observer, "rag")
    assert result is not None
    assert [item["index"] for item in json.loads(result)] == ["q1"]


def test_passes_through_non_json_text():
    observer = _RecordingObserver()
    assert annotate_mcp_search_results("plain text, not json", observer) is None
    assert observer.messages == []


def test_passes_through_string_list():
    observer = _RecordingObserver()
    assert annotate_mcp_search_results(json.dumps(["a", "b"]), observer) is None


def test_passes_through_chunks_without_identity_fields():
    observer = _RecordingObserver()
    chunks = [{"text": "only a long chunk without any identity fields at all"}]
    assert annotate_mcp_search_results(json.dumps(chunks), observer) is None


def test_passes_through_empty_results():
    observer = _RecordingObserver()
    assert annotate_mcp_search_results(json.dumps({"results": []}), observer) is None


def test_picks_retrieval_shaped_list_when_multiple_list_keys_present():
    # Review regression: the first candidate list key may hold a non-retrieval
    # list while the real chunks live under a later key.
    observer = _RecordingObserver()
    payload = {
        "code": 0,
        "items": [{"id": 1, "name": "stub entry", "content": "short"}],
        "chunks": RAG_RESULTS,
    }
    result = annotate_mcp_search_results(json.dumps(payload), observer, "rag")
    assert result is not None
    assert [item["index"] for item in json.loads(result)] == ["q1", "q2"]
    reported = json.loads(observer.messages[0][2])
    assert reported[0]["title"] == "Deployment guide"


def test_passes_through_scalar_json_payload():
    observer = _RecordingObserver()
    assert annotate_mcp_search_results(json.dumps(42), observer) is None
    assert annotate_mcp_search_results(json.dumps("a bare json string"), observer) is None
    assert observer.messages == []


def test_returns_none_without_observer():
    assert annotate_mcp_search_results(json.dumps(RAG_RESULTS), None) is None


# ---------------------------------------------------------------------------
# Result carrier unwrapping ({"result": ...} transport wrapper)
# ---------------------------------------------------------------------------

def test_annotates_json_string_result_carrier():
    # Regression from the tianzhou-beta datacenter tool: the MCP adapter wraps
    # the business JSON in a single-key {"result": "<JSON string>"} carrier,
    # which previously escaped retrieval detection entirely.
    observer = _RecordingObserver()
    business = {"code": 200, "results": RAG_RESULTS}
    carrier = json.dumps({"result": json.dumps(business)})
    result = annotate_mcp_search_results(carrier, observer, "datacenter_tools__2")
    assert result is not None
    assert [item["index"] for item in json.loads(result)] == ["q1", "q2"]
    assert len(observer.messages) == 1
    reported = json.loads(observer.messages[0][2])
    assert reported[0]["tool_sign"] == "q"
    assert reported[0]["cite_index"] == 1
    assert reported[0]["title"] == "Deployment guide"
    # Object-valued carriers are unwrapped the same way.
    observer = _RecordingObserver()
    object_carrier = json.dumps({"result": business})
    result = annotate_mcp_search_results(object_carrier, observer, "datacenter")
    assert result is not None
    assert [item["index"] for item in json.loads(result)] == ["q1", "q2"]


def test_annotates_nested_result_carrier():
    # Up to two nested carrier levels are unwrapped before detection.
    observer = _RecordingObserver()
    business = json.dumps({"code": 200, "results": RAG_RESULTS})
    nested = json.dumps({"result": json.dumps({"result": business})})
    result = annotate_mcp_search_results(nested, observer, "datacenter")
    assert result is not None
    assert [item["index"] for item in json.loads(result)] == ["q1", "q2"]
    reported = json.loads(observer.messages[0][2])
    assert [item["title"] for item in reported] == [
        "Deployment guide",
        "Troubleshooting handbook",
    ]


def test_passes_through_plain_text_result_carrier():
    # A carrier whose value is not JSON keeps the payload untouched, so plain
    # transport text is never mistaken for a retrieval result.
    observer = _RecordingObserver()
    carrier = json.dumps({"result": "plain text, not json"})
    assert annotate_mcp_search_results(carrier, observer) is None
    assert observer.messages == []


def test_passes_through_scalar_result_carrier():
    # A carrier whose value is neither a JSON string nor a container keeps the
    # payload untouched, so scalar transport values are never annotated.
    observer = _RecordingObserver()
    carrier = json.dumps({"result": 42})
    assert annotate_mcp_search_results(carrier, observer) is None
    assert observer.messages == []


def test_passes_through_multi_key_result_payload():
    # Only a sole "result" key marks a carrier; a business payload that merely
    # carries a "result" field among others is never misinterpreted.
    observer = _RecordingObserver()
    payload = {"result": [{"id": 1}], "status": "ok"}
    assert annotate_mcp_search_results(json.dumps(payload), observer) is None
    assert observer.messages == []


def test_passes_through_non_retrieval_list_inside_carrier():
    # The carrier is unwrapped, but retrieval shape checks still apply to the
    # decoded business payload before any annotation happens.
    observer = _RecordingObserver()
    business = {"results": [{"name": "stub entry", "content": "short"}]}
    carrier = json.dumps({"result": json.dumps(business)})
    assert annotate_mcp_search_results(carrier, observer) is None
    assert observer.messages == []


# ---------------------------------------------------------------------------
# Field mapping onto the unified search result message
# ---------------------------------------------------------------------------

def test_maps_data_platform_identity_fields_into_score_details():
    observer = _RecordingObserver()
    items = [{
        "title": "Product manual",
        "chunk_text": "Product feature overview with enough characters for detection.",
        "knowledge_doc_id": "doc-9f2",
        "chunk_id": "chk-31",
        "source": "vector",
        "chunk_type": "text",
        "pages": [3, 4],
        "file_url": "https://aidp.example.com/files/9",
        "score": 0.9,
    }]
    annotate_mcp_search_results(json.dumps(items), observer, "rag")
    reported = json.loads(observer.messages[0][2])
    assert reported[0]["filename"] == "doc-9f2"
    assert reported[0]["score_details"] == {
        "chunk_id": "chk-31",
        "knowledge_doc_id": "doc-9f2",
        "retrieval_source": "vector",
        "chunk_type": "text",
        "pages": [3, 4],
        "file_url": "https://aidp.example.com/files/9",
        "metadata": {},
    }


def test_metadata_fills_missing_fields():
    observer = _RecordingObserver()
    items = [{
        # Top-level identity field so detection passes; remaining attributes
        # live in the nested metadata mapping.
        "source": "wiki",
        "text": "Document chunk with metadata carrying the remaining attributes.",
        "metadata": {"title": "From Meta", "url": "https://example.com/m", "score": 0.66},
    }]
    annotate_mcp_search_results(json.dumps(items), observer, "rag")
    reported = json.loads(observer.messages[0][2])
    assert reported[0]["title"] == "From Meta"
    assert reported[0]["url"] == "https://example.com/m"
    assert reported[0]["score"] == "0.66"
    assert reported[0]["score_details"] == {
        "retrieval_source": "wiki",
        "metadata": {"title": "From Meta", "url": "https://example.com/m", "score": 0.66},
    }


def test_score_field_skips_boolean_values():
    observer = _RecordingObserver()
    items = [{
        "title": "Doc",
        "url": "https://example.com/s",
        "text": "Document chunk that is long enough to pass detection checks.",
        "score": True,
        "similarity": 0.87,
    }]
    annotate_mcp_search_results(json.dumps(items), observer, "rag")
    reported = json.loads(observer.messages[0][2])
    # The boolean must not shadow the numeric similarity (bool is an int subclass).
    assert reported[0]["score"] == "0.87"


def test_score_field_accepts_string_values():
    observer = _RecordingObserver()
    items = [{
        "title": "Doc",
        "url": "https://example.com/s",
        "text": "Document chunk that is long enough to pass detection checks.",
        "score": "high",
    }]
    annotate_mcp_search_results(json.dumps(items), observer, "rag")
    reported = json.loads(observer.messages[0][2])
    assert reported[0]["score"] == "high"


# ---------------------------------------------------------------------------
# Citation index continuity
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Image chunk rebuild (mirrors built-in AIDP search tool behavior)
# ---------------------------------------------------------------------------

IMAGE_CHUNK = {
    "title": "Architecture diagram",
    "url": "https://aidp.example.com/files/8",
    "text": 'Intro paragraph <img src="/md_image/diagram.png" alt="diagram"> closing sentence.',
    "chunk_type": "image",
    "file_url": "https://aidp.example.com/files/8",
}


def _proxy_builder(file_url):
    return "/proxy/" + file_url.rsplit("/", 1)[-1]


def test_builder_failure_skips_image_rebuild():
    observer = _RecordingObserver()

    def broken_builder(file_url):
        raise RuntimeError("signing key missing")

    result = annotate_mcp_search_results(
        json.dumps([IMAGE_CHUNK]), observer, "rag", broken_builder
    )
    assert result is not None
    # Only search content is reported; the chunk stays merely stripped.
    assert len(observer.messages) == 1
    reported = json.loads(observer.messages[0][2])
    assert "image_key" not in reported[0]
    assert "<img" not in reported[0]["text"]
    assert "/__aidp_image__/" not in json.loads(result)[0]["text"]


# ---------------------------------------------------------------------------
# Tool wrapper behavior
# ---------------------------------------------------------------------------

def test_wrap_async_forward_annotates_results():
    observer = _RecordingObserver()

    async def forward(query):
        return json.dumps(RAG_RESULTS)

    tool = wrap_mcp_tool_with_citation(SimpleNamespace(name="rag", forward=forward), observer)
    payload = json.loads(asyncio.run(tool.forward(query="deploy")))
    assert [item["index"] for item in payload] == ["q1", "q2"]


def test_wrap_is_idempotent():
    observer = _RecordingObserver()
    tool = _make_tool(json.dumps(RAG_RESULTS))
    wrapped = wrap_mcp_tool_with_citation(tool, observer)
    assert wrap_mcp_tool_with_citation(wrapped, observer) is wrapped
    payload = json.loads(wrapped.forward(query="deploy"))
    assert [item["index"] for item in payload] == ["q1", "q2"]


def test_wrap_tolerates_unwritable_citation_flag():
    class _SlotsTool:
        # No __dict__: writing the idempotency flag raises AttributeError
        # while the forward slot stays assignable.
        __slots__ = ("forward",)

        def __init__(self):
            self.forward = lambda query: json.dumps(RAG_RESULTS)

    observer = _RecordingObserver()
    tool = wrap_mcp_tool_with_citation(_SlotsTool(), observer)
    payload = json.loads(tool.forward(query="deploy"))
    assert [item["index"] for item in payload] == ["q1", "q2"]


def test_wrap_keeps_result_when_annotation_fails():
    class _BrokenObserver(_RecordingObserver):
        def reserve_citations(self, tool_sign, count):
            raise RuntimeError("boom")

    observer = _BrokenObserver()
    original = json.dumps(RAG_RESULTS)
    tool = wrap_mcp_tool_with_citation(_make_tool(original), observer)
    assert tool.forward(query="x") == original


# ---------------------------------------------------------------------------
# Compatibility with the real observer implementation
# ---------------------------------------------------------------------------

def test_works_with_real_message_observer():
    observer = RealMessageObserver()
    result = annotate_mcp_search_results(json.dumps(RAG_RESULTS), observer, "rag_search")
    assert result is not None
    # The real observer stores each emitted unit as a Message.to_json() string.
    matched = [
        json.loads(entry)
        for entry in observer.message_query
        if json.loads(entry).get("type") == RealProcessType.SEARCH_CONTENT.value
    ]
    assert len(matched) == 1
    reported = json.loads(matched[0]["content"])
    assert [item["cite_index"] for item in reported] == [1, 2]
    assert all(item["tool_sign"] == "q" for item in reported)


def _messages_for(observer, process_name):
    """Collect the harness observer's messages for a process type.

    The agent shares the genuine ``mcp_citation`` module imported above, so
    the recorded process type is the real enum member; match its value (or a
    plain string when the harness mock leaks through).
    """
    return [
        entry for entry in observer.messages
        if len(entry["args"]) >= 3
        and getattr(entry["args"][1], "value", entry["args"][1]) == process_name
    ]


# ---------------------------------------------------------------------------
# Integration: create_tool mcp branch wires the citation wrapper
# ---------------------------------------------------------------------------

def test_create_tool_mcp_branch_applies_citation_wrapper():
    observer = MessageObserver()
    agent = NexentAgent(observer=observer, model_config_list=[], stop_event=Event())
    template = SimpleNamespace(
        name="rag_search",
        inputs={"query": {}},
        forward=lambda query: json.dumps(RAG_RESULTS),
    )

    def create_lazy_tool(tool_config):
        # Lazy MCP collections build a fresh tool from the cached schema per
        # create_tool call; runs never share tool instances.
        return SimpleNamespace(name=template.name, inputs=dict(template.inputs), forward=template.forward)

    agent.mcp_tool_collection = SimpleNamespace(create_tool=create_lazy_tool)
    config = ToolConfig(
        class_name="rag_search", name="rag_search", description="RAG search",
        inputs="{}", output_type="string", params={}, source="mcp", metadata={},
    )
    tool = agent.create_tool(config)
    payload = json.loads(tool.forward(query="deploy"))
    assert [item["index"] for item in payload] == ["q1", "q2"]
    assert payload[0]["reference_mark"] == "[[q1]]"
    search_messages = _messages_for(observer, "search_content")
    assert len(search_messages) == 1
    reported = json.loads(search_messages[0]["args"][2])
    assert reported[0]["cite_index"] == 1
    assert reported[0]["tool_sign"] == "q"
    # The shared collection template must stay unwrapped.
    assert template.forward(query="deploy") == json.dumps(RAG_RESULTS)


def test_create_tool_mcp_branch_wires_metadata_image_url_builder():
    observer = MessageObserver()
    agent = NexentAgent(observer=observer, model_config_list=[], stop_event=Event())
    template = SimpleNamespace(
        name="rag_search",
        inputs={"query": {}},
        forward=lambda query: json.dumps([IMAGE_CHUNK]),
    )

    def create_lazy_tool(tool_config):
        # Lazy MCP collections build a fresh tool from the cached schema per
        # create_tool call; runs never share tool instances.
        return SimpleNamespace(name=template.name, inputs=dict(template.inputs), forward=template.forward)

    agent.mcp_tool_collection = SimpleNamespace(create_tool=create_lazy_tool)
    config = ToolConfig(
        class_name="rag_search", name="rag_search", description="RAG search",
        inputs="{}", output_type="string", params={}, source="mcp",
        metadata={"image_url_builder": _proxy_builder},
    )
    tool = agent.create_tool(config)
    payload = json.loads(tool.forward(query="diagram"))
    # The builder injected through tool metadata activates the rebuild.
    assert "/__aidp_image__/q1" in payload[0]["text"]
    picture_messages = _messages_for(observer, "picture_web")
    assert len(picture_messages) == 1
    assert json.loads(picture_messages[0]["args"][2]) == {"images_url": ["/proxy/8"]}
    reported = json.loads(_messages_for(observer, "search_content")[0]["args"][2])
    assert reported[0]["image_key"] == "q1"
