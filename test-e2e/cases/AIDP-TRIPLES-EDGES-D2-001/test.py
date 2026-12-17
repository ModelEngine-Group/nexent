# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""AIDP-TRIPLES-EDGES-D2-001: verify the triple management HTTP contract."""

import json

import httpx
import pytest
from ext_components.aidp.services import aidp_graph_service as graph


@pytest.mark.case_id("AIDP-TRIPLES-EDGES-D2-001")
@pytest.mark.stage("D2")
def test_ordinary_edges_protocol(monkeypatch):
    requests = []

    def provider(request):
        requests.append((request.method, request.url.path, json.loads(request.content)))
        rows = [
            {
                "head": {"id": "a", "node_type": "entity", "name": "A", "attrs": {}},
                "edge": {"id": "e2", "relation": "uses", "attrs": {"chunk_ids": ["c1"]}},
                "tail": {"id": "b", "node_type": "entity", "name": "B", "attrs": {}},
                "total_count": 5 if len(requests) == 1 else 1,
            }
        ]
        if len(requests) == 3:
            rows[0]["edge"] = {"id": "t", "relation": "custom", "attrs": {"is_terminology": True}}
            return httpx.Response(200, json={"edges": rows, "total_count": 41000})
        if len(requests) == 4:
            rows[0].pop("total_count")
            rows[0]["edge"] = {"id": "m", "relation": "alias_of", "attrs": {"score": 0, "is_confirmed": False}}
            return httpx.Response(200, json={"edges": rows, "total_count": 1})
        if len(requests) == 1:
            rows.insert(0, {
                **rows[0], "edge": {"id": "e1", "relation": "text_conclude", "attrs": {}},
                "tail": {"id": "c", "name": "C", "node_type": "original_text", "attrs": {"chunk_id": "c1"}},
            })
            return httpx.Response(200, json={"success": True, "error_code": 0, "data": {"edges": rows}})
        return httpx.Response(200, json={"edges": rows})

    path = "/KnowledgeBase/Tenants/fixture/KnowledgeBases/kb/KnowledgeGraph/Edges"
    args = ("https://aidp.invalid", "fixture", "kb")
    monkeypatch.setattr(graph, "_resolve_tenant_id", lambda: "fixture")
    with httpx.Client(transport=httpx.MockTransport(provider)) as client:
        monkeypatch.setattr(graph.http_client_manager, "get_sync_client", lambda **kwargs: client)
        page = graph.query_graph_triples_impl(*args, page=2, page_size=2, group="ordinary")
        assert requests == [("POST", path, {
            "edge_limit_begin": 2, "edge_limit_count": 2, "contains_count": True,
            "relation_filter": {"is_terminology": False},
        })]
        chunk, fact = page["ordinary"]
        assert (chunk["source"], chunk["relation"], chunk["target"]) == ("A", "text_conclude", "C")
        assert chunk["target_type"] == "original_text" and chunk["chunk_ids"] == ["c1"]
        assert (fact["source"], fact["relation"], fact["target"]) == ("A", "uses", "B")
        assert fact["chunk_ids"] == ["c1"]
        assert page["total_edge_count"] == 5 and page["has_more"] is True

        filtered = graph.query_graph_triples_impl(*args, page=1, page_size=2, group="ordinary", relation="uses")
        assert requests[1:] == [("POST", path, {
            "edge_limit_begin": 0, "edge_limit_count": 2, "contains_count": True,
            "relation_filter": {"is_terminology": False, "relation": "uses"},
        })]
        assert filtered["ordinary"] == [fact]
        assert filtered["total_edge_count"] == 1 and filtered["has_more"] is False

        terms = graph.query_graph_triples_impl(*args, group="terminology")
        assert terms["total_edge_count"] == 41000 and terms["terminology"][0]["relation"] == "custom"
        mappings = graph.query_graph_triples_impl(
            *args, group="mappings", entity_name="A", standard_name="B", is_confirmed=False,
        )
        mapping, = mappings["mappings"]
        assert (mapping["entity"], mapping["standard"], mapping["score"]) == ("A", "B", 0)
        assert mapping["is_confirmed"] is False and mappings["total_edge_count"] == 1
        window = {"edge_limit_begin": 0, "edge_limit_count": 20, "contains_count": True}
        assert requests[2:] == [
            ("POST", path, {**window, "relation_filter": {"is_terminology": True, "relation": {"ne": "alias_of"}}}),
            ("POST", path, {**window, "relation_filter": {
                "relation": "alias_of", "entity_name": "A", "standard_name": "B", "is_confirmed": False,
            }}),
        ]
