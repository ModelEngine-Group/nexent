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

def test_annotates_json_list_results():
    observer = _RecordingObserver()
    result = annotate_mcp_search_results(json.dumps(RAG_RESULTS), observer, "rag_search")
    assert result is not None
    payload = json.loads(result)
    assert [item["index"] for item in payload] == ["q1", "q2"]
    assert payload[0]["reference_mark"] == "[[q1]]"
    assert payload[0]["title"] == "Deployment guide"
    assert len(observer.messages) == 1
    agent_name, process_type, content = observer.messages[0]
    assert agent_name == ""
    assert process_type == RealProcessType.SEARCH_CONTENT
    reported = json.loads(content)
    assert reported[0]["tool_sign"] == "q"
    assert reported[0]["cite_index"] == 1
    assert reported[0]["search_type"] == "rag_search"


def test_annotates_nested_results_object():
    observer = _RecordingObserver()
    payload = {"code": 0, "results": RAG_RESULTS}
    result = annotate_mcp_search_results(json.dumps(payload), observer, "rag")
    assert result is not None
    assert [item["index"] for item in json.loads(result)] == ["q1", "q2"]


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


def test_passes_through_non_string_result():
    observer = _RecordingObserver()
    assert annotate_mcp_search_results({"direct": "dict"}, observer) is None


def test_passes_through_string_list():
    observer = _RecordingObserver()
    assert annotate_mcp_search_results(json.dumps(["a", "b"]), observer) is None


def test_passes_through_tool_listing_output():
    # Shape used by installed-tool listings: identity fields but no text-like fields.
    observer = _RecordingObserver()
    listing = [
        {
            "tool_id": 1,
            "name": "send_email",
            "description": "Send an email to a recipient",
            "source": "mcp",
            "score": 0.5,
        }
    ]
    assert annotate_mcp_search_results(json.dumps(listing), observer) is None


def test_passes_through_chunks_without_identity_fields():
    observer = _RecordingObserver()
    chunks = [{"text": "only a long chunk without any identity fields at all"}]
    assert annotate_mcp_search_results(json.dumps(chunks), observer) is None


def test_passes_through_short_text():
    observer = _RecordingObserver()
    items = [{"title": "t", "text": "short"}]
    assert annotate_mcp_search_results(json.dumps(items), observer) is None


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


def test_passes_through_when_no_list_is_retrieval_shaped():
    # Review regression: none of the candidate lists matching the shape means
    # the payload stays unannotated instead of latching onto the first list.
    observer = _RecordingObserver()
    payload = {
        "items": [{"id": 1, "name": "stub entry", "content": "short"}],
        "data": [{"name": "cfg", "content": "tiny"}],
    }
    assert annotate_mcp_search_results(json.dumps(payload), observer) is None
    assert observer.messages == []


def test_logs_annotation_with_tool_name(caplog):
    # Detection is heuristic: an INFO signal names the annotated tool so a
    # misdetection (e.g. a ticket list) is traceable in agent logs.
    observer = _RecordingObserver()
    with caplog.at_level(logging.INFO, logger="nexent.core.agents.mcp_citation"):
        annotate_mcp_search_results(json.dumps(RAG_RESULTS), observer, "rag_search")
    assert "2 retrieval-shaped item(s)" in caplog.text
    assert "'rag_search'" in caplog.text


def test_passes_through_scalar_json_payload():
    observer = _RecordingObserver()
    assert annotate_mcp_search_results(json.dumps(42), observer) is None
    assert annotate_mcp_search_results(json.dumps("a bare json string"), observer) is None
    assert observer.messages == []


def test_retrieval_heuristic_rejects_empty_items():
    # Defensive branch: an empty item list is never a retrieval result.
    assert _looks_like_retrieval_result([]) is False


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

def test_maps_field_aliases_and_defaults():
    observer = _RecordingObserver()
    items = [{
        "doc_title": "Handbook",
        "link": "https://example.com/a",
        "chunk_content": "Chunk body long enough to pass detection thresholds.",
        "publish_date": "2026-03-04",
        "similarity": 0.75,
        "file_name": "handbook.pdf",
    }]
    annotate_mcp_search_results(json.dumps(items), observer, "rag")
    reported = json.loads(observer.messages[0][2])
    assert reported[0]["title"] == "Handbook"
    assert reported[0]["url"] == "https://example.com/a"
    assert reported[0]["text"].startswith("Chunk body")
    assert reported[0]["published_date"] == "2026-03-04"
    assert reported[0]["score"] == "0.75"
    assert reported[0]["filename"] == "handbook.pdf"
    assert reported[0]["source_type"] == "url"
    assert reported[0]["score_details"] is None


def test_maps_chunk_text_field_alias():
    observer = _RecordingObserver()
    items = [{
        "title": "Doc",
        "url": "https://example.com/c",
        "chunk_text": "Document body carried in the chunk_text alias field.",
    }]
    result = annotate_mcp_search_results(json.dumps(items), observer, "rag")
    assert result is not None
    payload = json.loads(result)
    assert payload[0]["text"] == "Document body carried in the chunk_text alias field."
    reported = json.loads(observer.messages[0][2])
    assert reported[0]["text"].startswith("Document body")
    assert reported[0]["title"] == "Doc"
    assert reported[0]["url"] == "https://example.com/c"


def test_strips_html_image_tags_from_text():
    observer = _RecordingObserver()
    items = [{
        "title": "Doc",
        "url": "https://example.com/i",
        "text": 'Intro paragraph <img src="/md_image/chunk.png" alt="diagram"> closing sentence.',
    }]
    result = annotate_mcp_search_results(json.dumps(items), observer, "rag")
    assert result is not None
    payload = json.loads(result)
    assert "<img" not in payload[0]["text"]
    assert payload[0]["text"] == "Intro paragraph  closing sentence."
    reported = json.loads(observer.messages[0][2])
    assert "<img" not in reported[0]["text"]
    assert reported[0]["text"] == payload[0]["text"]


def test_maps_file_url_attachment_field():
    observer = _RecordingObserver()
    items = [{
        "title": "Report.pdf",
        "chunk_text": "Annual report summary with enough characters to pass checks.",
        "file_url": "https://aidp.example.com/files/9",
        "score": 0.9,
    }]
    annotate_mcp_search_results(json.dumps(items), observer, "rag")
    reported = json.loads(observer.messages[0][2])
    assert reported[0]["url"] == "https://aidp.example.com/files/9"
    assert reported[0]["source_type"] == "url"
    assert reported[0]["score_details"]["file_url"] == "https://aidp.example.com/files/9"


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


def test_knowledge_doc_id_falls_back_to_filename():
    observer = _RecordingObserver()
    items = [{
        # Data-platform payload without title/filename: the document id keeps
        # the citation card traceable through the filename fallback chain.
        "knowledge_doc_id": "doc-9f2",
        "chunk_id": "chk-31",
        "chunk_text": "Data-platform chunk without title or file name fields.",
    }]
    annotate_mcp_search_results(json.dumps(items), observer, "rag")
    reported = json.loads(observer.messages[0][2])
    assert reported[0]["filename"] == "doc-9f2"
    assert reported[0]["source_type"] == "file"
    assert reported[0]["score_details"]["knowledge_doc_id"] == "doc-9f2"


def test_real_filename_wins_over_knowledge_doc_id_fallback():
    observer = _RecordingObserver()
    items = [{
        "title": "Doc",
        "filename": "manual.pdf",
        "knowledge_doc_id": "doc-9f2",
        "chunk_text": "Chunk body long enough to pass detection thresholds.",
    }]
    annotate_mcp_search_results(json.dumps(items), observer, "rag")
    reported = json.loads(observer.messages[0][2])
    assert reported[0]["filename"] == "manual.pdf"
    assert reported[0]["score_details"]["knowledge_doc_id"] == "doc-9f2"


def test_defaults_to_file_source_type_without_url():
    observer = _RecordingObserver()
    items = [{"title": "Doc", "text": "A local document chunk long enough for checks."}]
    annotate_mcp_search_results(json.dumps(items), observer, "rag")
    reported = json.loads(observer.messages[0][2])
    assert reported[0]["source_type"] == "file"
    assert reported[0]["url"] == ""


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


def test_model_payload_preserves_unmapped_fields():
    # Review regression: a ticket-like list that trips the retrieval heuristic
    # must not lose its business fields in the model-facing payload.
    observer = _RecordingObserver()
    tickets = [{
        "id": 42,
        "name": "Printer broken",
        "content": "The office printer jams on every duplex print job.",
        "status": "open",
        "priority": "high",
        "assignee": "bob",
    }]
    result = annotate_mcp_search_results(json.dumps(tickets), observer, "tickets")
    assert result is not None
    payload = json.loads(result)[0]
    # Unified citation keys keep their normalized values.
    assert payload["title"] == "Printer broken"
    assert payload["text"] == "The office printer jams on every duplex print job."
    assert payload["index"] == "q1"
    assert payload["reference_mark"] == "[[q1]]"
    # Business fields survive verbatim; text/title aliases are not duplicated.
    assert payload["id"] == 42
    assert payload["status"] == "open"
    assert payload["priority"] == "high"
    assert payload["assignee"] == "bob"
    assert "name" not in payload
    assert "content" not in payload


def test_model_payload_citation_keys_win_on_collision():
    observer = _RecordingObserver()
    items = [{
        "title": "Doc",
        "text": "A long enough document chunk for detection.",
        "index": 99,
        "reference_mark": "boom",
        "status": "open",
    }]
    result = annotate_mcp_search_results(json.dumps(items), observer, "rag")
    assert result is not None
    payload = json.loads(result)[0]
    assert payload["index"] == "q1"
    assert payload["reference_mark"] == "[[q1]]"
    assert payload["status"] == "open"


def test_model_payload_preserves_metadata_and_score_fields():
    # Fields consumed by the UI citation card are still kept for the model:
    # annotation only adds citation metadata, it never removes tool data.
    observer = _RecordingObserver()
    items = [{
        "title": "Doc",
        "url": "https://example.com/m",
        "text": "A long enough document chunk for detection.",
        "similarity": 0.9,
        "metadata": {"tenant": "acme"},
    }]
    result = annotate_mcp_search_results(json.dumps(items), observer, "rag")
    assert result is not None
    payload = json.loads(result)[0]
    assert payload["url"] == "https://example.com/m"
    assert payload["similarity"] == 0.9
    assert payload["metadata"] == {"tenant": "acme"}


# ---------------------------------------------------------------------------
# Citation index continuity
# ---------------------------------------------------------------------------

def test_citation_indexes_are_continuous_across_calls():
    observer = _RecordingObserver()
    first = annotate_mcp_search_results(json.dumps(RAG_RESULTS[:1]), observer, "rag")
    second = annotate_mcp_search_results(json.dumps(RAG_RESULTS), observer, "rag")
    assert [item["index"] for item in json.loads(first)] == ["q1"]
    assert [item["index"] for item in json.loads(second)] == ["q2", "q3"]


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


def test_rebuilds_image_chunk_with_builder():
    observer = _RecordingObserver()
    result = annotate_mcp_search_results(
        json.dumps([IMAGE_CHUNK]), observer, "rag", _proxy_builder
    )
    assert result is not None
    # Search content entry carries the image key and the stripped text.
    assert len(observer.messages) == 2
    search_type, search_content = observer.messages[0][1], observer.messages[0][2]
    assert search_type == RealProcessType.SEARCH_CONTENT
    reported = json.loads(search_content)
    assert reported[0]["image_key"] == "q1"
    assert "<img" not in reported[0]["text"]
    # Model payload embeds the marker instruction to copy into the answer.
    payload = json.loads(result)
    assert "/__aidp_image__/q1" in payload[0]["text"]
    assert "Copy this marker unchanged" in payload[0]["text"]
    # Proxy URLs are delivered on the picture-web channel.
    picture_type, picture_content = observer.messages[1][1], observer.messages[1][2]
    assert picture_type == RealProcessType.PICTURE_WEB
    assert json.loads(picture_content) == {"images_url": ["/proxy/8"]}


def test_multiple_image_chunks_emit_urls_in_order():
    observer = _RecordingObserver()
    second = {
        **IMAGE_CHUNK,
        "title": "Flow chart",
        "url": "https://aidp.example.com/files/9",
        "file_url": "https://aidp.example.com/files/9",
    }
    text_chunk = {
        "title": "Doc",
        "url": "https://example.com/t",
        "text": "Plain text chunk long enough to pass detection checks.",
    }
    annotate_mcp_search_results(
        json.dumps([IMAGE_CHUNK, text_chunk, second]), observer, "rag", _proxy_builder
    )
    reported = json.loads(observer.messages[0][2])
    assert reported[0]["image_key"] == "q1"
    assert "image_key" not in reported[1]
    assert reported[2]["image_key"] == "q3"
    assert json.loads(observer.messages[1][2]) == {"images_url": ["/proxy/8", "/proxy/9"]}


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


def test_builder_empty_url_skips_image_rebuild():
    observer = _RecordingObserver()
    result = annotate_mcp_search_results(
        json.dumps([IMAGE_CHUNK]), observer, "rag", lambda file_url: ""
    )
    assert result is not None
    assert len(observer.messages) == 1
    assert "image_key" not in json.loads(observer.messages[0][2])[0]


def test_non_image_chunk_is_not_rebuilt():
    observer = _RecordingObserver()
    items = [{**IMAGE_CHUNK, "chunk_type": "text"}]
    annotate_mcp_search_results(json.dumps(items), observer, "rag", _proxy_builder)
    assert len(observer.messages) == 1
    assert "image_key" not in json.loads(observer.messages[0][2])[0]


def test_image_chunk_without_file_url_is_not_rebuilt():
    observer = _RecordingObserver()
    items = {k: v for k, v in IMAGE_CHUNK.items() if k != "file_url"}
    annotate_mcp_search_results(json.dumps([items]), observer, "rag", _proxy_builder)
    assert len(observer.messages) == 1
    assert "image_key" not in json.loads(observer.messages[0][2])[0]


def test_image_chunk_without_builder_stays_stripped():
    observer = _RecordingObserver()
    result = annotate_mcp_search_results(json.dumps([IMAGE_CHUNK]), observer, "rag")
    assert result is not None
    # Same fallback as built-in AIDP search tools without a URL builder.
    assert len(observer.messages) == 1
    reported = json.loads(observer.messages[0][2])
    assert "image_key" not in reported[0]
    assert "<img" not in reported[0]["text"]


# ---------------------------------------------------------------------------
# Tool wrapper behavior
# ---------------------------------------------------------------------------

def test_wrap_sync_forward_annotates_results():
    observer = _RecordingObserver()
    tool = wrap_mcp_tool_with_citation(_make_tool(json.dumps(RAG_RESULTS)), observer)
    payload = json.loads(tool.forward(query="deploy"))
    assert [item["index"] for item in payload] == ["q1", "q2"]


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


def test_wrap_without_observer_returns_tool_unchanged():
    tool = _make_tool(json.dumps(RAG_RESULTS))
    assert wrap_mcp_tool_with_citation(tool, None) is tool


def test_wrap_passes_builder_to_annotation():
    observer = _RecordingObserver()
    tool = wrap_mcp_tool_with_citation(
        _make_tool(json.dumps([IMAGE_CHUNK])), observer, _proxy_builder
    )
    payload = json.loads(tool.forward(query="diagram"))
    assert "/__aidp_image__/q1" in payload[0]["text"]
    assert len(observer.messages) == 2
    assert json.loads(observer.messages[1][2]) == {"images_url": ["/proxy/8"]}


def test_wrap_preserves_non_retrieval_output():
    observer = _RecordingObserver()
    tool = wrap_mcp_tool_with_citation(_make_tool(json.dumps({"status": "ok"})), observer)
    assert tool.forward(query="x") == json.dumps({"status": "ok"})
    assert observer.messages == []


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
