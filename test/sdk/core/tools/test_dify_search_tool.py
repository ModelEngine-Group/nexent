# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from typing import List
from unittest.mock import ANY, MagicMock, patch

import httpx
import pytest
from pytest_mock import MockFixture

from sdk.nexent.core.tools.dify_search_tool import DifySearchTool
from sdk.nexent.core.utils.observer import MessageObserver, ProcessType


@pytest.fixture
def mock_observer() -> MessageObserver:
    observer = MagicMock(spec=MessageObserver)
    observer.lang = "en"
    return observer


@pytest.fixture
def dify_tool(mock_observer: MessageObserver) -> DifySearchTool:
    with patch("sdk.nexent.core.tools.dify_search_tool.http_client_manager") as mock_manager:
        mock_client = MagicMock()
        mock_manager.get_sync_client.return_value = mock_client
        tool = DifySearchTool(
            server_url="https://api.dify.ai/v1",
            api_key="test_api_key",
            dataset_ids='["dataset1", "dataset2"]',
            top_k=3,
            observer=mock_observer,
            rerank=False,
        )
        # Store the mock client for tests to use
        tool._mock_http_client = mock_client
        return tool


def test_disjoint_scope_skips_dify_retrieval(dify_tool):
    notice = json.loads(dify_tool.forward("query", index_names=["other"]))

    assert "No requested knowledge bases are available" in notice
    dify_tool._mock_http_client.post.assert_not_called()


def _build_search_response(records: List[dict] = None, query: str = "test query"):
    if records is None:
        records = [
            {
                "segment": {
                    "content": "test content 1",
                    "document": {
                        "id": "doc1",
                        "name": "document1.txt"
                    }
                },
                "score": 0.9
            },
            {
                "segment": {
                    "content": "test content 2",
                    "document": {
                        "id": "doc2",
                        "name": "document2.txt"
                    }
                },
                "score": 0.8
            }
        ]
    return {"query": query, "records": records}


def _build_download_url_response(download_url: str = "https://download.example.com/file.pdf"):
    return {"download_url": download_url}


class TestDifySearchToolInit:
    def test_init_success(self, mock_observer: MessageObserver):
        tool = DifySearchTool(
            server_url="https://api.dify.ai/v1",
            api_key="test_key",
            dataset_ids='["ds1", "ds2"]',
            top_k=5,
            observer=mock_observer,
            rerank=False,
        )

        assert tool.server_url == "https://api.dify.ai/v1"
        assert tool.dataset_ids == ["ds1", "ds2"]
        assert tool.api_key == "test_key"
        assert tool.top_k == 5
        assert tool.observer is mock_observer
        assert tool.record_ops == 1

    @pytest.mark.parametrize("server_url,expected_error", [
        ("", "server_url is required and must be a non-empty string"),
        (None, "server_url is required and must be a non-empty string"),
    ])
    def test_init_invalid_server_url(self, server_url, expected_error):
        with pytest.raises(ValueError) as excinfo:
            DifySearchTool(
                server_url=server_url,
                api_key="test_key",
                dataset_ids='["ds1"]',
            )
        assert expected_error in str(excinfo.value)

    @pytest.mark.parametrize("api_key,expected_error", [
        ("", "api_key is required and must be a non-empty string"),
        (None, "api_key is required and must be a non-empty string"),
    ])
    def test_init_invalid_api_key(self, api_key, expected_error):
        with pytest.raises(ValueError) as excinfo:
            DifySearchTool(
                server_url="https://api.dify.ai/v1",
                api_key=api_key,
                dataset_ids='["ds1"]',
            )
        assert expected_error in str(excinfo.value)

    @pytest.mark.parametrize("dataset_ids,expected_error", [
        ([], "dataset_ids is required and must be a non-empty JSON string array or list"),
        ("", "dataset_ids is required and must be a non-empty JSON string array or list"),
        (None, "dataset_ids is required and must be a non-empty JSON string array or list"),
    ])
    def test_init_invaliddataset_ids(self, dataset_ids, expected_error):
        with pytest.raises(ValueError) as excinfo:
            DifySearchTool(
                server_url="https://api.dify.ai/v1",
                api_key="test_key",
                dataset_ids=dataset_ids,
            )
        assert expected_error in str(excinfo.value)

    def test_init_dataset_ids_as_list(self, mock_observer: MessageObserver):
        """Test dataset_ids can be passed as a Python list instead of JSON string."""
        tool = DifySearchTool(
            server_url="https://api.dify.ai/v1",
            api_key="test_key",
            dataset_ids=["ds1", "ds2", "ds3"],
            observer=mock_observer,
            rerank=False,
        )

        assert tool.dataset_ids == ["ds1", "ds2", "ds3"]
        assert len(tool.dataset_ids) == 3

    @pytest.mark.parametrize("invalid_json,expected_error_contains", [
        ("invalid_json", "dataset_ids must be a valid JSON string array or list"),
        ("{key: value}", "dataset_ids must be a valid JSON string array or list"),
        ("{'key': 'value'}", "dataset_ids must be a valid JSON string array or list"),
        ("123", "dataset_ids must be a non-empty array of strings"),
    ])
    def test_init_invalid_json_format(self, invalid_json, expected_error_contains, mock_observer: MessageObserver):
        """Test dataset_ids with invalid JSON format raises appropriate error."""
        with pytest.raises(ValueError) as excinfo:
            DifySearchTool(
                server_url="https://api.dify.ai/v1",
                api_key="test_key",
                dataset_ids=invalid_json,
                observer=mock_observer,
                rerank=False,
            )
        assert expected_error_contains in str(excinfo.value)

class TestGetDocumentDownloadUrl:
    def test_get_document_download_url_request_error(self, dify_tool: DifySearchTool):
        dify_tool._mock_http_client.get.side_effect = httpx.RequestError("Connection error", request=MagicMock())

        url = dify_tool._get_document_download_url("doc1", "dataset1")

        assert url == ""

    def test_get_document_download_url_json_decode_error(self, dify_tool: DifySearchTool):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.side_effect = json.JSONDecodeError("Invalid JSON", "", 0)
        dify_tool._mock_http_client.get.return_value = mock_response

        url = dify_tool._get_document_download_url("doc1", "dataset1")

        assert url == ""

    def test_get_document_download_url_missing_key(self, dify_tool: DifySearchTool):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {}  # Missing download_url key
        dify_tool._mock_http_client.get.return_value = mock_response

        url = dify_tool._get_document_download_url("doc1", "dataset1")

        assert url == ""


class TestSearchDifyKnowledgeBase:
    def test_search_dify_knowledge_base_json_decode_error(self, dify_tool: DifySearchTool):
        response = MagicMock()
        response.status_code = 200
        response.json.side_effect = json.JSONDecodeError("Invalid JSON", "", 0)
        dify_tool._mock_http_client.post.return_value = response

        with pytest.raises(Exception) as excinfo:
            dify_tool._search_dify_knowledge_base("test query", 3, "semantic_search", "dataset1")

        assert "Failed to parse Dify API response" in str(excinfo.value)

class TestForward:
    def _setup_success_flow(self, tool: DifySearchTool):
        # Mock search method to return records
        search_response = {
            "query": "test query",
            "records": [
                {
                    "segment": {
                        "content": "test content 1",
                        "document": {
                            "id": "doc1",
                            "name": "document1.txt"
                        }
                    },
                    "score": 0.9
                }
            ]
        }

        # Mock download URL response
        download_response = {"download_url": "https://download.example.com/doc1.pdf"}

        # Set up responses for both post and get calls
        mock_search_response = MagicMock()
        mock_search_response.status_code = 200
        mock_search_response.json.return_value = search_response

        mock_download_response = MagicMock()
        mock_download_response.status_code = 200
        mock_download_response.json.return_value = download_response

        # Configure mock client to return different responses based on URL
        def mock_post(url, **kwargs):
            if "/retrieve" in url:
                return mock_search_response
            else:
                raise ValueError(f"Unexpected URL: {url}")

        def mock_get(url, **kwargs):
            if "/upload-file" in url:
                return mock_download_response
            else:
                raise ValueError(f"Unexpected URL: {url}")

        tool._mock_http_client.post.side_effect = mock_post
        tool._mock_http_client.get.side_effect = mock_get

    def test_forward_no_observer(self):
        with patch("sdk.nexent.core.tools.dify_search_tool.http_client_manager") as mock_manager:
            mock_client = MagicMock()
            mock_manager.get_sync_client.return_value = mock_client
            tool = DifySearchTool(
                server_url="https://api.dify.ai/v1",
                api_key="test_api_key",
                dataset_ids='["dataset1"]',
                observer=None,
                rerank=False,
            )
            tool._mock_http_client = mock_client
            self._setup_success_flow(tool)

            # Should not raise and should not call observer
            result_json = tool.forward("query")
            assert len(json.loads(result_json)) == 1

    def test_forward_no_results(self, dify_tool: DifySearchTool):
        # Mock empty search results
        search_response = {"query": "test query", "records": []}

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = search_response

        dify_tool._mock_http_client.post.return_value = mock_response

        with pytest.raises(Exception) as excinfo:
            dify_tool.forward("test query")

        # The exception message includes the prefix "Error searching Dify knowledge base: "
        assert "No results found!" in str(excinfo.value)
        assert "Error searching Dify knowledge base" in str(excinfo.value)

    def test_forward_search_api_error(self, dify_tool: DifySearchTool):
        dify_tool._mock_http_client.post.side_effect = httpx.RequestError("API error", request=MagicMock())

        with pytest.raises(Exception) as excinfo:
            dify_tool.forward("test query")

        assert "Error searching Dify knowledge base" in str(excinfo.value)
        assert "Dify API request failed" in str(excinfo.value)

        # URL should be empty string due to download failure


class TestDifySearchToolRerank:
    """Tests for DifySearchTool rerank functionality."""

    def test_init_without_rerank_params(self, mock_observer: MessageObserver):
        """Test initialization without rerank parameters (defaults)."""
        tool = DifySearchTool(
            server_url="https://api.dify.ai/v1",
            api_key="test_key",
            dataset_ids='["ds1"]',
            observer=mock_observer,
        )

        assert tool.rerank is False
        assert tool.rerank_model_name == ""
        assert tool.rerank_model is None

    def test_forward_with_rerank_enabled(self, mock_observer: MessageObserver):
        """Test forward method when rerank is enabled and model is provided."""
        with patch("sdk.nexent.core.tools.dify_search_tool.http_client_manager") as mock_manager:
            mock_client = MagicMock()
            mock_manager.get_sync_client.return_value = mock_client

            # Create mock rerank model
            mock_rerank_model = MagicMock()
            mock_rerank_model.rerank.return_value = [
                {"index": 1, "relevance_score": 0.95, "document": "content 2"},
                {"index": 0, "relevance_score": 0.85, "document": "content 1"},
            ]

            tool = DifySearchTool(
                server_url="https://api.dify.ai/v1",
                api_key="test_api_key",
                dataset_ids='["dataset1"]',
                top_k=3,
                rerank=True,
                rerank_model_name="gte-rerank-v2",
                rerank_model=mock_rerank_model,
                observer=mock_observer,
            )

            # Setup mock search response
            search_response = {
                "query": "test query",
                "records": [
                    {
                        "segment": {"content": "content 1", "document": {"id": "doc1", "name": "doc1.txt"}},
                        "score": 0.9
                    },
                    {
                        "segment": {"content": "content 2", "document": {"id": "doc2", "name": "doc2.txt"}},
                        "score": 0.8
                    }
                ]
            }

            mock_search_response = MagicMock()
            mock_search_response.status_code = 200
            mock_search_response.json.return_value = search_response

            mock_download_response = MagicMock()
            mock_download_response.status_code = 200
            mock_download_response.json.return_value = {"download_url": "https://example.com/file.pdf"}

            mock_client.post.return_value = mock_search_response
            mock_client.get.return_value = mock_download_response

            result_json = tool.forward("test query")
            results = json.loads(result_json)

            # Verify rerank was called
            mock_rerank_model.rerank.assert_called_once()
            call_args = mock_rerank_model.rerank.call_args
            assert call_args[1]["query"] == "test query"
            assert len(call_args[1]["documents"]) == 2

    def test_forward_rerank_error_continues(self, mock_observer: MessageObserver):
        """Test that forward continues when rerank raises an exception."""
        with patch("sdk.nexent.core.tools.dify_search_tool.http_client_manager") as mock_manager:
            mock_client = MagicMock()
            mock_manager.get_sync_client.return_value = mock_client

            # Create mock rerank model that raises exception
            mock_rerank_model = MagicMock()
            mock_rerank_model.rerank.side_effect = Exception("Rerank API error")

            tool = DifySearchTool(
                server_url="https://api.dify.ai/v1",
                api_key="test_api_key",
                dataset_ids='["dataset1"]',
                top_k=3,
                rerank=True,
                rerank_model=mock_rerank_model,
                observer=mock_observer,
            )

            # Setup mock search response
            search_response = {
                "query": "test query",
                "records": [
                    {
                        "segment": {"content": "content 1", "document": {"id": "doc1", "name": "doc1.txt"}},
                        "score": 0.9
                    }
                ]
            }

            mock_search_response = MagicMock()
            mock_search_response.status_code = 200
            mock_search_response.json.return_value = search_response

            mock_download_response = MagicMock()
            mock_download_response.status_code = 200
            mock_download_response.json.return_value = {"download_url": "https://example.com/file.pdf"}

            mock_client.post.return_value = mock_search_response
            mock_client.get.return_value = mock_download_response

            # Should not raise, should continue with original results
            result_json = tool.forward("test query")
            assert result_json is not None


class TestDifySearchToolEdgeCases:
    """Edge case tests for DifySearchTool."""

    def test_get_document_download_url_empty_id(self, mock_observer: MessageObserver):
        """Test _get_document_download_url returns empty string for empty document_id."""
        with patch("sdk.nexent.core.tools.dify_search_tool.http_client_manager") as mock_manager:
            mock_client = MagicMock()
            mock_manager.get_sync_client.return_value = mock_client

            tool = DifySearchTool(
                server_url="https://api.dify.ai/v1",
                api_key="test_api_key",
                dataset_ids='["dataset1"]',
                observer=mock_observer,
                rerank=False,
            )

            result = tool._get_document_download_url("")
            assert result == ""

    def test_get_document_download_url_request_error(self, mock_observer: MessageObserver):
        """Test _get_document_download_url handles RequestError."""
        import httpx
        with patch("sdk.nexent.core.tools.dify_search_tool.http_client_manager") as mock_manager:
            mock_client = MagicMock()
            mock_manager.get_sync_client.return_value = mock_client
            mock_client.get.side_effect = httpx.RequestError("request failed")

            tool = DifySearchTool(
                server_url="https://api.dify.ai/v1",
                api_key="test_api_key",
                dataset_ids='["dataset1"]',
                observer=mock_observer,
                rerank=False,
            )

            result = tool._get_document_download_url("doc123", "dataset1")
            assert result == ""

    def test_get_document_download_url_http_status_error(self, mock_observer: MessageObserver):
        """Test _get_document_download_url handles HTTPStatusError."""
        import httpx
        with patch("sdk.nexent.core.tools.dify_search_tool.http_client_manager") as mock_manager:
            mock_client = MagicMock()
            mock_manager.get_sync_client.return_value = mock_client

            mock_response = MagicMock()
            mock_response.raise_for_status.side_effect = httpx.HTTPStatusError(
                "404 Not Found", request=MagicMock(), response=MagicMock()
            )
            mock_client.get.return_value = mock_response

            tool = DifySearchTool(
                server_url="https://api.dify.ai/v1",
                api_key="test_api_key",
                dataset_ids='["dataset1"]',
                observer=mock_observer,
                rerank=False,
            )

            result = tool._get_document_download_url("doc123", "dataset1")
            assert result == ""

    def test_get_document_download_url_json_decode_error(self, mock_observer: MessageObserver):
        """Test _get_document_download_url handles JSONDecodeError."""
        import json
        with patch("sdk.nexent.core.tools.dify_search_tool.http_client_manager") as mock_manager:
            mock_client = MagicMock()
            mock_manager.get_sync_client.return_value = mock_client

            mock_response = MagicMock()
            mock_response.raise_for_status = MagicMock()
            mock_response.json.side_effect = json.JSONDecodeError("invalid json", "", 0)
            mock_client.get.return_value = mock_response

            tool = DifySearchTool(
                server_url="https://api.dify.ai/v1",
                api_key="test_api_key",
                dataset_ids='["dataset1"]',
                observer=mock_observer,
                rerank=False,
            )

            result = tool._get_document_download_url("doc123", "dataset1")
            assert result == ""

    def test_get_document_download_url_missing_key(self, mock_observer: MessageObserver):
        """Test _get_document_download_url handles missing download_url key."""
        with patch("sdk.nexent.core.tools.dify_search_tool.http_client_manager") as mock_manager:
            mock_client = MagicMock()
            mock_manager.get_sync_client.return_value = mock_client

            mock_response = MagicMock()
            mock_response.raise_for_status = MagicMock()
            mock_response.json.return_value = {}  # No download_url key
            mock_client.get.return_value = mock_response

            tool = DifySearchTool(
                server_url="https://api.dify.ai/v1",
                api_key="test_api_key",
                dataset_ids='["dataset1"]',
                observer=mock_observer,
                rerank=False,
            )

            result = tool._get_document_download_url("doc123", "dataset1")
            assert result == ""

    def test_batch_get_download_urls_with_empty_document_id(self, mock_observer: MessageObserver):
        """Test _batch_get_download_urls handles empty document_id."""
        with patch("sdk.nexent.core.tools.dify_search_tool.http_client_manager") as mock_manager, \
             patch.object(DifySearchTool, "_get_document_download_url", return_value=""):

            mock_client = MagicMock()
            mock_manager.get_sync_client.return_value = mock_client

            tool = DifySearchTool(
                server_url="https://api.dify.ai/v1",
                api_key="test_api_key",
                dataset_ids='["dataset1"]',
                observer=mock_observer,
                rerank=False,
            )

            # Include an empty document_id in the pairs
            result = tool._batch_get_download_urls([("", "dataset1"), ("doc123", "dataset1")])
            assert result == {("", "dataset1"): "", ("doc123", "dataset1"): ""}

    def test_batch_get_download_urls_preserves_dataset_identity(self, dify_tool: DifySearchTool):
        """Keep download links distinct when two datasets reuse a document ID."""
        with patch.object(
            DifySearchTool,
            "_get_document_download_url",
            side_effect=lambda document_id, dataset_id: f"https://api.dify.ai/{dataset_id}/{document_id}",
        ):
            result = dify_tool._batch_get_download_urls([("doc1", "dataset1"), ("doc1", "dataset2")])

        assert result == {
            ("doc1", "dataset1"): "https://api.dify.ai/dataset1/doc1",
            ("doc1", "dataset2"): "https://api.dify.ai/dataset2/doc1",
        }

    def test_search_dify_knowledge_base_missing_records_key(self, mock_observer: MessageObserver):
        """Test _search_dify_knowledge_base raises when records key is missing."""
        with patch("sdk.nexent.core.tools.dify_search_tool.http_client_manager") as mock_manager:
            mock_client = MagicMock()
            mock_manager.get_sync_client.return_value = mock_client

            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {"query": "test"}  # Missing "records" key
            mock_response.raise_for_status = MagicMock()
            mock_client.post.return_value = mock_response

            tool = DifySearchTool(
                server_url="https://api.dify.ai/v1",
                api_key="test_api_key",
                dataset_ids='["dataset1"]',
                observer=mock_observer,
                rerank=False,
            )

            with pytest.raises(Exception, match="Unexpected Dify API response format"):
                tool._search_dify_knowledge_base("test", 3, "semantic_search", "dataset1")
