# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""AIDP-TRIPLES-EDGES-D2-001: verify the ordinary triple consumer's HTTP contract."""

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
