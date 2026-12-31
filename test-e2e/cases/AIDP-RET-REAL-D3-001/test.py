# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Controlled-provider graph fallback and score contract for both AIDP wrappers."""
from __future__ import annotations

import json

import httpx
import pytest

from nexent.core.ext_components.aidp.aidp_search_tool import AidpSearchTool
from nexent.core.ext_components.aidp.retrieval_client import AidpRetrievalError
from nexent.core.ext_components.aidp.retrieval_config import validate_config
from nexent.core.tools.ind_aidp_search_tool import IndependentAidpSearchError, IndependentAidpSearchTool
from nexent.core.utils.observer import MessageObserver
from shared.ext_knowledge import runner_url

CASE_ID = "AIDP-RET-REAL-D3-001"
KB_ID = "aidp-kb-product"


def _tools(config: dict):
    resolved = validate_config(config)
    return [
        tool_class(
            server_url=runner_url(""), api_key="mock-aidp-key", tenant_id="aidp",
            kds_list=[KB_ID], **resolved,
        )
        for tool_class in (AidpSearchTool, IndependentAidpSearchTool)
    ]


def _clear_wire() -> None:
    with httpx.Client(timeout=15, trust_env=False) as mock:
        response = mock.post(runner_url("/_wire-log/clear"))
    assert response.status_code == 200


def _wire_payloads() -> list[dict]:
    with httpx.Client(timeout=15, trust_env=False) as mock:
        response = mock.get(runner_url("/_wire-log"), params={"limit": 200})
    assert response.status_code == 200
    return [json.loads(record["request_body"]) for record in response.json().get("records") or []
            if "FusionSearch" in str(record.get("path"))]


def _run(tool, query: str = "AIDP Search capability") -> tuple[dict, list[dict]]:
    tool.observer = MessageObserver()
    if isinstance(tool, AidpSearchTool):
        tool.set_allowed_kds([KB_ID])
    with httpx.Client() as http:
        tool._http_client = http
        result = json.loads(tool.forward(query))
    messages = [json.loads(raw) for raw in tool.observer.get_cached_message()]
    content = next((m["content"] for m in messages if m["type"] == "search_content"), "[]")
    return result, json.loads(content)


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage("D3")
@pytest.mark.asyncio
async def test_graph_fallback_and_normalized_scores_against_authorized_provider():
    graph_only = {
        "search_method": "graph_search",
        "top_k": 10,
        "graph_score_threshold": 0.0,
        "reranking_enable": True,
        "graph_reranking_enable": True, "with_logic_chain": True,
    }
    for tool in _tools(graph_only):
        _clear_wire()
        result, chunks = _run(tool)
        payloads = _wire_payloads()
        # A graph-only request must stay graph-only: no hidden vector fallback.
        assert len(payloads) == 1, "the client issued an extra fallback request"
        payload = payloads[0]
        assert payload["search_method"] == "graph_search"
        assert "hybrid_search_config" not in payload
        assert payload["graph_search_config"] == {
            "graph_score_threshold": 0.0, "graph_reranking_enable": True, "with_logic_chain": True,
        }, "a zero graph cap must be normalized to the provider default and omitted"
        assert result["results"] == [], "the controlled provider has no graph edge for this seed"
        assert chunks == []

    hybrid_graph = {
        "search_method": "vector_search|graph_search",
        "top_k": 10,
        "vector_candidates": 10,
        "vector_score_threshold": 0.0,
        "graph_score_threshold": 0.0,
        "reranking_enable": False,
        "graph_reranking_enable": False, "with_logic_chain": True,
        "multi_modal": False,
    }
    for tool in _tools(hybrid_graph):
        _clear_wire()
        result, chunks = _run(tool)
        payloads = _wire_payloads()
        assert len(payloads) == 1
        payload = payloads[0]
        assert payload["search_method"] == "vector_search|graph_search"
        hybrid = payload["hybrid_search_config"]
        assert "hybrid_top_k" not in hybrid
        assert hybrid["vector_candidates"] == 10 and hybrid["vector_score_threshold"] == 0.0
        assert payload["graph_search_config"] == {
            "graph_score_threshold": 0.0, "graph_reranking_enable": False, "with_logic_chain": True,
        }
        assert result["results"], "the hybrid provider path returned no seed chunk"
        for chunk in chunks:
            score = float(chunk["score"])
            assert score == score, "score must not be NaN"
            source = chunk["score_details"].get("retrieval_source") or {}
            assert set(source.get("methods") or []) <= {"vector_search", "full_text_search", "graph_search"}
            assert source.get("methods"), "retrieval_source must name the serving channel"

    finite = {
        "search_method": "vector_search|full_text_search|graph_search",
        "top_k": 10,
        "hybrid_top_k": 6,
        "graph_top_k": 3,
        "vector_candidates": 10,
        "full_text_candidates": 10,
        "vector_score_threshold": 0.0,
        "full_text_score_threshold": 0.0,
        "graph_score_threshold": 0.0,
        "reranking_enable": True,
        "reranking_mode": "jargon_coverage",
        "graph_reranking_enable": True,
    }
    for tool in _tools(finite):
        _clear_wire()
        result, chunks = _run(tool)
        payloads = _wire_payloads()
        assert len(payloads) == 1
        payload = payloads[0]
        assert payload["reranking_mode"] == "jargon_coverage"
        assert payload["hybrid_search_config"]["hybrid_top_k"] == 6
        assert payload["graph_search_config"]["graph_top_k"] == 3
        assert result["results"]
        assert all(float(chunk["score"]) >= 0 for chunk in chunks), chunks

    # Invalid caps still fail before provider HTTP.
    with pytest.raises(ValueError):
        _tools({**finite, "hybrid_top_k": 11})
    assert AidpRetrievalError is IndependentAidpSearchError
