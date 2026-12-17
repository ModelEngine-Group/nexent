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
                "head": {"id": "a", "name": "A"},
                "edge": {"relation": "uses", "attrs": {"chunk_ids": ["c1"]}},
                "tail": {"id": "b", "name": "B"},
                "total_count": 5 if len(requests) == 1 else 1,
            }
        ]
        if len(requests) == 1:
            rows.insert(0, {**rows[0], "edge": {"relation": "text_conclude"}})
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
        assert page["ordinary"] == [
            {"source": "A", "relation": "uses", "target": "B", "chunk_ids": ["c1"], "status": None}
        ]
        assert page["total_edge_count"] == 5 and page["has_more"] is True

        filtered = graph.query_graph_triples_impl(*args, page=1, page_size=2, group="ordinary", relation="uses")
        assert requests[1:] == [("POST", path, {
            "edge_limit_begin": 0, "edge_limit_count": 2, "contains_count": True,
            "relation_filter": {"is_terminology": False, "relation": "uses"},
        })]
        assert filtered["ordinary"] == page["ordinary"]
        assert filtered["total_edge_count"] == 1 and filtered["has_more"] is False
