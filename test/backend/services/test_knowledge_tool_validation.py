# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace

import httpx
import pytest

from contracts.errors.exceptions import ToolExecutionException, ValidationError
from contracts.tool import ToolValidateRequest
from management.services.tool import validation
from nexent.core.tools import haotian_search_tool


@pytest.fixture
def haotian_request(mocker):
    async def run_locally(_job, function, *args, **kwargs):
        return function(*args)

    mocker.patch.object(validation, "run_blocking", side_effect=run_locally)
    client = mocker.patch.object(haotian_search_tool.http_client_manager, "get_sync_client").return_value
    url = "https://haotian.example/retrieve"
    request = ToolValidateRequest(
        name="haotian_search",
        source="local",
        inputs={"query": "term", "index_names": [" selected "]},
        params={
            "list_url": "https://haotian.example/datasets",
            "retrieve_url": url,
            "authorization": "Bearer fixture",
            "index_names": ["other", "selected"],
        },
    )
    client.post.return_value = httpx.Response(
        200, request=httpx.Request("POST", url), json={"records": [{"content": "found"}]},
    )
    return request, client


@pytest.mark.asyncio
async def test_validation_passes_canonical_query_and_scope_to_provider(haotian_request):
    request, client = haotian_request

    await validation.validate_tool_impl(request, "tenant", "user")

    client.post.assert_called_once()
    assert client.post.call_args.kwargs["json"]["query"] == "term"
    assert client.post.call_args.kwargs["json"]["dataset_ids"] == ["selected"]
    assert request.inputs["index_names"] == [" selected "]
    assert request.params["index_names"] == ["other", "selected"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("inputs", "config_patch", "message"), [
    ({"query": "term", "index_names": '["selected"]'}, {}, "index_names must be an array"),
    ({"query": "term"}, {"dataset_ids": ["unauthorized"]}, "index_names conflicts with dataset_ids"),
    ({"query": " "}, {}, "query is required"),
])
async def test_invalid_knowledge_arguments_return_validation_error_without_http(
    haotian_request, inputs, config_patch, message,
):
    request, client = haotian_request
    request.inputs = inputs
    request.params.update(config_patch)

    with pytest.raises(ValidationError, match=message):
        await validation.validate_tool_impl(request, "tenant", "user")

    client.post.assert_not_called()


@pytest.mark.asyncio
async def test_non_argument_value_error_is_reported_as_a_tool_failure(monkeypatch, haotian_request):
    def invalid_response(self, query: str, index_names: list[str] | None = None) -> str:
        raise ValueError("provider response is invalid")

    request, _ = haotian_request
    monkeypatch.setattr(haotian_search_tool.HaotianSearchTool, "forward", invalid_response)
    with pytest.raises(ToolExecutionException, match="provider response is invalid"):
        await validation.validate_tool_impl(request, "tenant", "user")


@pytest.mark.parametrize("allowed", [["accessible"], []])
def test_native_tool_validation_checks_permissions_before_loading_embedding(mocker, allowed):
    class NativeSearch:
        def __init__(
            self, index_names, vdb_core, embedding_model, rerank_model,
            display_name_to_index_map, allowed_index_names, document_paths,
        ):
            instantiate(index_names, embedding_model, display_name_to_index_map, allowed_index_names)

        def forward(self, query, index_names):
            return search(query, index_names)

    instantiate = mocker.Mock()
    search = mocker.Mock(return_value="matches")
    embedding = SimpleNamespace()
    mocker.patch.object(validation, "_get_tool_class_by_name", return_value=NativeSearch)
    filter_indices = mocker.patch.object(
        validation.ElasticSearchService, "filter_accessible_indices", return_value=allowed,
    )
    get_embedding = mocker.patch.object(
        validation, "get_embedding_model_by_index_name", return_value=(embedding, 1, None),
    )
    mocker.patch.object(validation, "get_vector_db_core")
    get_names = mocker.patch.object(
        validation, "get_knowledge_name_map_by_index_names", return_value={"accessible": "Visible name"},
    )
    configured = ["hidden", "accessible"]

    def validate():
        return validation._validate_local_tool(
            "knowledge_base_search", {"query": "term", "index_names": ["accessible"]},
            {"index_names": configured}, "tenant", "user",
        )

    if allowed:
        assert validate() == "matches"
        get_embedding.assert_called_once_with("tenant", "accessible")
        get_names.assert_called_once_with(["accessible"], tenant_id="tenant")
        instantiate.assert_called_once_with(configured, embedding, {"Visible name": "accessible"}, allowed)
        search.assert_called_once_with("term", ["accessible"])
    else:
        with pytest.raises(ToolExecutionException, match="No configured knowledge bases are accessible"):
            validate()
        get_embedding.assert_not_called()
        get_names.assert_not_called()
        instantiate.assert_not_called()
        search.assert_not_called()
    filter_indices.assert_called_once_with(configured, user_id="user", tenant_id="tenant")
