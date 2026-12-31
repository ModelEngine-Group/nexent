# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Model representation of directed FusionSearch graphs."""

import json
from unittest.mock import Mock

import httpx
import pytest
from nexent.core.ext_components.aidp.retrieval_client import AidpRetrievalError, post_fusion_search
from nexent.core.ext_components.aidp.trace_graph import compact_trace_graph, emit_trace_graph
from nexent.core.utils.tools_common_message import build_knowledge_search_response


@pytest.mark.parametrize(
    "graph",
    [
        None,
        {},
        [],
        "invalid",
        {"nodes": [], "edges": []},
        {"nodes": [None, {}, {"graph_id": []}], "edges": [None, {"source": "x"}]},
    ],
)
def test_empty_or_malformed_graph_does_not_change_legacy_response(graph):
    args = ([{"text": "chunk"}], ["kb"], [], [], False, False)
    assert compact_trace_graph(graph) is None
    assert build_knowledge_search_response(
        *args, trace_graph=compact_trace_graph(graph)
    ) == (build_knowledge_search_response(*args))


def test_high_degree_preserves_every_edge_and_does_not_merge_same_name_entities():
    ids = [f"entity:hash-{i}" for i in range(1001)]
    nodes = [{"graph_id": name, "label": "entity", "text": "同名实体"} for name in ids]
    edges = [
        {
            "source": ids[0],
            "target": node,
            "relation": "使用",
            "weight": 0.84987598657608,
        }
        for node in ids[1:]
    ]
    edges.extend(
        [
            {"source": ids[0], "target": ids[1], "relation": "使用", "weight": 0},
            {"source": ids[0], "target": ids[1], "relation": "管理"},
            {"source": ids[1], "target": ids[0], "relation": "使用", "weight": 1},
            {"source": ids[0], "target": ids[0], "relation": "self", "weight": 0.3},
        ]
    )
    trace = compact_trace_graph({"nodes": nodes, "edges": edges})
    assert len(trace["nodes"]) == len(nodes)
    assert "hash-" not in json.dumps(trace)
    assert trace["edges"] == [
        ["E1", "使用", f"E{i}", 0.84987598657608] for i in range(2, 1002)
    ] + [
        ["E1", "使用", "E2", 0],
        ["E1", "管理", "E2", None],
        ["E2", "使用", "E1", 1],
        ["E1", "self", "E1", 0.3],
    ]
    assert trace["relation_definitions"] == {}


def test_graph_only_result_does_not_invent_citations_or_report_no_information():
    trace = compact_trace_graph(
        {
            "nodes": [
                {"graph_id": "event:x", "label": "event", "score": 0, "text": "发布"},
                {"graph_id": "event:x", "score": float("nan")},
                {"graph_id": "unknown:x", "text": "Other"},
            ],
            "edges": [
                {
                    "source": "event:x",
                    "target": "original_text:xyz",
                    "relation": "event_2_chunk",
                    "weight": float("inf"),
                    "graph_id": "private-id",
                },
                {"source": [], "target": "bogus", "relation": "ignored"},
            ],
        }
    )
    raw = build_knowledge_search_response(
        [], ["kb"], [], [], False, True, trace_graph=trace
    )
    assert "No relevant information" not in raw and "private-id" not in raw
    assert "result_index" not in raw
    result = json.loads(raw)
    assert result["results"] == []
    assert result["trace_graph"]["nodes"] == {
        "V1": {"text": "发布", "score": 0, "label": "event"},
        "N1": {"label": "unknown", "text": "Other"},
        "C1": {"label": "chunk"},
    }
    assert result["trace_graph"]["edges"] == [["V1", "event_2_chunk", "C1", None]]
    denied = build_knowledge_search_response(
        [], [], ["kb"], [], False, True, trace_graph=trace
    )
    assert "trace_graph" not in json.loads(denied)


def test_only_exact_builtin_relations_get_definitions():
    names = [
        "text_conclude",
        "node_2_event",
        "event_2_chunk",
        "synonym",
        "CHUNK_HOP",
        "alias_of",
        "cite",
        "implicit_cite",
        "has_version",
    ]
    trace = compact_trace_graph(
        {
            "edges": [
                {"source": "entity:a", "target": "entity:b", "relation": key}
                for key in names + ["chunk_hop", "is_a", "is-a", "对比"]
            ]
        }
    )
    assert set(trace["relation_definitions"]) == set(names)
    assert all(text.isascii() for text in trace["relation_definitions"].values())
    assert "target document explicitly cites the source" in trace["relation_definitions"]["cite"]
    assert "standard term" in trace["relation_definitions"]["CHUNK_HOP"]
    assert "possible citation" in trace["relation_definitions"]["implicit_cite"]
    assert [edge[1] for edge in trace["edges"][-3:]] == ["is_a", "is-a", "对比"]
    assert trace["edges"][-1] == ["E1", "对比", "E2", None]


def test_unrequested_trace_is_ignored():
    client = Mock()
    url = "https://aidp.invalid/retrieval"
    client.post.return_value = httpx.Response(
        200,
        request=httpx.Request("POST", url),
        json={"result": [], "trace_graph": {"nodes": [{"graph_id": "entity:x"}]}},
    )
    response = post_fusion_search(
        client, url, "fixture", {"search_method": "vector_search"}
    )
    assert response.trace_graph is None


def test_metadata_failure_preserves_provider_error_without_unfiltered_retry():
    reason = "field 'area' is not registered on KDS 'B'"
    client = Mock()
    client.post.return_value = httpx.Response(
        400, json={"error": {"code": 1002, "message": reason}},
        request=httpx.Request("POST", "https://aidp.invalid"),
    )
    payload = {"metadata_condition": {"conditions": [{"name": "area"}]}}
    with pytest.raises(AidpRetrievalError) as caught:
        post_fusion_search(client, "https://aidp.invalid", "private-key", payload)
    assert "1002" in str(caught.value) and reason in str(caught.value)
    assert client.post.call_count == 1 and client.post.call_args.kwargs["json"] == payload


def test_observer_keeps_graph_and_only_actual_citation_keys():
    from nexent.core.utils.observer import ProcessType

    observer = Mock()
    emit_trace_graph(observer, None, [], "query")
    observer.add_message.assert_not_called()
    graph = {"nodes": {"n1": "UPS", "n2": "Power"}, "edges": [["n1", "alias_of", "n2"]]}
    emit_trace_graph(observer, graph, [{"index": "j1"}, {}, {"index": "j3"}], "query")
    observer.add_message.assert_called_once()
    _, kind, content = observer.add_message.call_args.args
    assert kind == ProcessType.AIDP_TRACE_GRAPH
    assert json.loads(content) == {"trace_graph": graph, "query": "query", "citation_keys": ["j1", "j3"]}
