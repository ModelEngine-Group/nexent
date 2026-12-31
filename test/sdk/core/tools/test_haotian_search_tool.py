# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json

import httpx
import pytest

from nexent.core.tools import haotian_search_tool


@pytest.fixture
def retrieval(mocker):
    url = "https://haotian.example/retrieve"
    client = mocker.patch.object(haotian_search_tool.http_client_manager, "get_sync_client").return_value
    client.post.return_value = httpx.Response(
        200,
        request=httpx.Request("POST", url),
        json={"records": [{"title": "Selected document", "content": "Selected text"}]},
    )
    tool = haotian_search_tool.HaotianSearchTool(
        list_url="https://haotian.example/datasets",
        retrieve_url=url,
        authorization="Bearer fixture",
        dataset_ids=["library-a", "library-b"],
    )
    return tool, client


@pytest.mark.parametrize("selection", [
    {"index_names": ["library-b"]},
    {"dataset_ids": '["library-b"]'},
])
def test_selected_scope_and_default_parameters_reach_haotian(retrieval, selection):
    tool, client = retrieval

    [result] = json.loads(tool.forward("search terms", **selection))
    assert (result["title"], result["text"]) == ("Selected document", "Selected text")
    client.post.assert_called_once_with(
        "https://haotian.example/retrieve",
        headers={"Content-Type": "application/json", "Authorization": "Bearer fixture"},
        json={
            "query": "search terms",
            "dataset_ids": ["library-b"],
            "retrieval_model": {
                "search_method": "keyword_search",
                "reranking_enable": False,
                "reranking_model": {"reranking_provider_name": "", "reranking_model_name": ""},
                "weights": {
                    "keyword_setting": {"keyword_weight": 0.1},
                    "vector_setting": {
                        "vector_weight": 0.3, "embedding_provider_name": "", "embedding_model_name": "",
                    },
                },
                "top_k": 3,
                "score_threshold_enabled": False,
                "score_threshold": None,
            },
        },
    )
    assert tool.observer is None
    assert tool.rerank_model is None

    tool.forward("next search")
    assert client.post.call_args.kwargs["json"]["dataset_ids"] == ["library-a", "library-b"]


def test_out_of_scope_selection_skips_haotian(retrieval):
    tool, client = retrieval

    notice = json.loads(tool.forward("search terms", index_names=["other"]))

    assert "No requested knowledge bases are available" in notice
    client.post.assert_not_called()


def test_blank_query_skips_haotian(retrieval):
    tool, client = retrieval

    with pytest.raises(ValueError, match="query is required"):
        tool.forward(" ", index_names=["library-a"])

    client.post.assert_not_called()
