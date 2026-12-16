# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from datetime import datetime
from unittest.mock import ANY, MagicMock, patch

import httpx
import pytest
from pytest_mock import MockFixture

from sdk.nexent.core.tools.idata_search_tool import IdataSearchTool
from sdk.nexent.core.utils.observer import MessageObserver, ProcessType


@pytest.fixture
def mock_observer() -> MessageObserver:
    """Create a mock observer for testing"""
    observer = MagicMock(spec=MessageObserver)
    observer.lang = "en"
    return observer


@pytest.fixture
def idata_tool(mock_observer: MessageObserver) -> IdataSearchTool:
    """Create IdataSearchTool instance for testing"""
    with patch("sdk.nexent.core.tools.idata_search_tool.http_client_manager") as mock_manager:
        mock_client = MagicMock()
        mock_manager.get_sync_client.return_value = mock_client
        tool = IdataSearchTool(
            server_url="https://api.idata.example.com",
            api_key="test_api_key",
            user_id="test_user_id",
            knowledge_space_id="test_knowledge_space_id",
            dataset_ids='["kb1", "kb2"]',
            rerank_model_id="test_rerank_model_id",
            top_k=5,
            similarity_threshold=0.5,
            keyword_similarity_weight=0.1,
            vector_similarity_weight=0.3,
            observer=mock_observer,
        )
        # Store the mock client for tests to use
        tool._mock_http_client = mock_client
        return tool


def test_disjoint_scope_skips_idata_retrieval(idata_tool):
    notice = json.loads(idata_tool.forward("query", index_names=["other"]))

    assert "No requested knowledge bases are available" in notice
    idata_tool._mock_http_client.post.assert_not_called()


def _build_search_response(chunks=None, retrieval_data_count=1):
    """Helper function to build mock search response"""
    if chunks is None:
        chunks = [
            {
                "documentId": "doc1",
                "documentName": "document1.txt",
                "content": "test content 1",
                "datasetId": "kb1",
                "createTime": 1609459200000,  # 2021-01-01 00:00:00 in milliseconds
                "reRankScore": 0.9,
                "vsScore": 0.8,
                "esScore": 0.7,
                "title": "Test Document 1"
            },
            {
                "documentId": "doc2",
                "documentName": "document2.txt",
                "content": "test content 2",
                "datasetId": "kb2",
                "createTime": 1609545600000,  # 2021-01-02 00:00:00 in milliseconds
                "reRankScore": 0.85,
                "vsScore": 0.75,
                "esScore": 0.65,
                "title": "Test Document 2"
            }
        ]

    retrieval_data = []
    for i in range(retrieval_data_count):
        retrieval_data.append({"chunks": chunks})

    return {
        "code": "1",
        "msg": "success",
        "data": {
            "retrievalData": retrieval_data
        }
    }


class TestIdataSearchToolInit:
    """Test IdataSearchTool initialization"""

    @pytest.mark.parametrize("server_url,expected_error", [
        ("", "server_url is required and must be a non-empty string"),
        (None, "server_url is required and must be a non-empty string"),
    ])
    def test_init_invalid_server_url(self, server_url, expected_error, mock_observer: MessageObserver):
        """Test initialization with invalid server_url"""
        with pytest.raises(ValueError) as excinfo:
            IdataSearchTool(
                server_url=server_url,
                api_key="test_api_key",
                user_id="test_user_id",
                knowledge_space_id="test_knowledge_space_id",
                dataset_ids='["kb1"]',
                rerank_model_id="test_rerank_model_id",
                observer=mock_observer,
            )
        assert expected_error in str(excinfo.value)

    @pytest.mark.parametrize("api_key,expected_error", [
        ("", "api_key is required and must be a non-empty string"),
        (None, "api_key is required and must be a non-empty string"),
    ])
    def test_init_invalid_api_key(self, api_key, expected_error, mock_observer: MessageObserver):
        """Test initialization with invalid api_key"""
        with pytest.raises(ValueError) as excinfo:
            IdataSearchTool(
                server_url="https://api.idata.example.com",
                api_key=api_key,
                user_id="test_user_id",
                knowledge_space_id="test_knowledge_space_id",
                dataset_ids='["kb1"]',
                rerank_model_id="test_rerank_model_id",
                observer=mock_observer,
            )
        assert expected_error in str(excinfo.value)

    @pytest.mark.parametrize("user_id,expected_error", [
        ("", "user_id is required and must be a non-empty string"),
        (None, "user_id is required and must be a non-empty string"),
    ])
    def test_init_invalid_user_id(self, user_id, expected_error, mock_observer: MessageObserver):
        """Test initialization with invalid user_id"""
        with pytest.raises(ValueError) as excinfo:
            IdataSearchTool(
                server_url="https://api.idata.example.com",
                api_key="test_api_key",
                user_id=user_id,
                knowledge_space_id="test_knowledge_space_id",
                dataset_ids='["kb1"]',
                rerank_model_id="test_rerank_model_id",
                observer=mock_observer,
            )
        assert expected_error in str(excinfo.value)

    @pytest.mark.parametrize("knowledge_space_id,expected_error", [
        ("", "knowledge_space_id is required and must be a non-empty string"),
        (None, "knowledge_space_id is required and must be a non-empty string"),
    ])
    def test_init_invalid_knowledge_space_id(self, knowledge_space_id, expected_error, mock_observer: MessageObserver):
        """Test initialization with invalid knowledge_space_id"""
        with pytest.raises(ValueError) as excinfo:
            IdataSearchTool(
                server_url="https://api.idata.example.com",
                api_key="test_api_key",
                user_id="test_user_id",
                knowledge_space_id=knowledge_space_id,
                dataset_ids='["kb1"]',
                rerank_model_id="test_rerank_model_id",
                observer=mock_observer,
            )
        assert expected_error in str(excinfo.value)

    @pytest.mark.parametrize("rerank_model_id,expected_error", [
        ("", "rerank_model_id is required and must be a non-empty string"),
        (None, "rerank_model_id is required and must be a non-empty string"),
    ])
    def test_init_invalid_rerank_model_id(self, rerank_model_id, expected_error, mock_observer: MessageObserver):
        """Test initialization with invalid rerank_model_id"""
        with pytest.raises(ValueError) as excinfo:
            IdataSearchTool(
                server_url="https://api.idata.example.com",
                api_key="test_api_key",
                user_id="test_user_id",
                knowledge_space_id="test_knowledge_space_id",
                dataset_ids='["kb1"]',
                rerank_model_id=rerank_model_id,
                observer=mock_observer,
            )
        assert expected_error in str(excinfo.value)

    @pytest.mark.parametrize("dataset_ids,expected_error", [
        ([], "dataset_ids is required and must be a non-empty JSON string array or list"),
        ("", "dataset_ids is required and must be a non-empty JSON string array or list"),
        (None, "dataset_ids is required and must be a non-empty JSON string array or list"),
        ("[]", "dataset_ids must be a non-empty array of strings"),
    ])
    def test_init_invalid_dataset_ids(self, dataset_ids, expected_error, mock_observer: MessageObserver):
        """Test initialization with invalid dataset_ids"""
        with pytest.raises(ValueError) as excinfo:
            IdataSearchTool(
                server_url="https://api.idata.example.com",
                api_key="test_api_key",
                user_id="test_user_id",
                knowledge_space_id="test_knowledge_space_id",
                dataset_ids=dataset_ids,
                rerank_model_id="test_rerank_model_id",
                observer=mock_observer,
            )
        assert expected_error in str(excinfo.value)

    def test_init_dataset_ids_as_list(self, mock_observer: MessageObserver):
        """Test dataset_ids can be passed as a Python list"""
        with patch("sdk.nexent.core.tools.idata_search_tool.http_client_manager") as mock_manager:
            mock_client = MagicMock()
            mock_manager.get_sync_client.return_value = mock_client

            tool = IdataSearchTool(
                server_url="https://api.idata.example.com",
                api_key="test_api_key",
                user_id="test_user_id",
                knowledge_space_id="test_knowledge_space_id",
                dataset_ids=["kb1", "kb2", "kb3"],
                rerank_model_id="test_rerank_model_id",
                observer=mock_observer,
            )

            assert tool.dataset_ids == ["kb1", "kb2", "kb3"]

    @pytest.mark.parametrize("invalid_json,expected_error_contains", [
        ("invalid_json", "dataset_ids must be a valid JSON string array or list"),
        ("{key: value}", "dataset_ids must be a valid JSON string array or list"),
        ("123", "dataset_ids must be a non-empty array of strings"),
    ])
    def test_init_invalid_json_format(self, invalid_json, expected_error_contains, mock_observer: MessageObserver):
        """Test dataset_ids with invalid JSON format"""
        with pytest.raises(ValueError) as excinfo:
            IdataSearchTool(
                server_url="https://api.idata.example.com",
                api_key="test_api_key",
                user_id="test_user_id",
                knowledge_space_id="test_knowledge_space_id",
                dataset_ids=invalid_json,
                rerank_model_id="test_rerank_model_id",
                observer=mock_observer,
            )
        assert expected_error_contains in str(excinfo.value)

class TestBuildDownloadUrl:
    """Test _build_download_url method"""

    def test_build_download_url_empty_document_id(self, idata_tool: IdataSearchTool):
        """Test download URL building with empty document_id"""
        url = idata_tool._build_download_url("", "kb1")
        assert url == ""

    def test_build_download_url_uses_only_an_unambiguous_searched_id(self, idata_tool):
        assert idata_tool._build_download_url("doc1", "") == ""
        url = idata_tool._build_download_url("doc1", "", ["kb2"])
        assert "knowledgeBaseId=kb2" in url
        assert idata_tool._build_download_url("doc1", "kb1", ["kb2"]) == ""

    def test_build_download_url_no_dataset_ids(self, mock_observer: MessageObserver):
        """Test download URL building when dataset_ids is empty"""
        with patch("sdk.nexent.core.tools.idata_search_tool.http_client_manager") as mock_manager:
            mock_client = MagicMock()
            mock_manager.get_sync_client.return_value = mock_client

            tool = IdataSearchTool(
                server_url="https://api.idata.example.com",
                api_key="test_api_key",
                user_id="test_user_id",
                knowledge_space_id="test_knowledge_space_id",
                dataset_ids='["kb1"]',
                rerank_model_id="test_rerank_model_id",
                observer=mock_observer,
            )
            # Manually set dataset_ids to empty to test edge case
            tool.dataset_ids = []

            url = tool._build_download_url("doc1", "")
            assert url == ""


class TestSearchIdataKnowledgeBase:
    """Test _search_idata_knowledge_base method"""

    def test_search_idata_knowledge_base_http_status_error(self, idata_tool: IdataSearchTool):
        """Test search with HTTPStatusError"""
        idata_tool._mock_http_client.post.side_effect = httpx.HTTPStatusError(
            "HTTP error", request=MagicMock(), response=MagicMock()
        )

        payload = {"userId": "test_user_id", "question": "test query"}

        with pytest.raises(Exception) as excinfo:
            idata_tool._search_idata_knowledge_base(payload)

        assert "iData API HTTP error" in str(excinfo.value)

    def test_search_idata_knowledge_base_json_decode_error(self, idata_tool: IdataSearchTool):
        """Test search with JSONDecodeError"""
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_response.json.side_effect = json.JSONDecodeError("Invalid JSON", "", 0)
        idata_tool._mock_http_client.post.return_value = mock_response

        payload = {"userId": "test_user_id", "question": "test query"}

        with pytest.raises(Exception) as excinfo:
            idata_tool._search_idata_knowledge_base(payload)

        assert "Failed to parse iData API response" in str(excinfo.value)

    def test_search_idata_knowledge_base_invalid_code(self, idata_tool: IdataSearchTool):
        """Test search with invalid response code"""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "code": "0",
            "msg": "Error message"
        }
        mock_response.raise_for_status = MagicMock()
        idata_tool._mock_http_client.post.return_value = mock_response

        payload = {"userId": "test_user_id", "question": "test query"}

        with pytest.raises(Exception) as excinfo:
            idata_tool._search_idata_knowledge_base(payload)

        assert "iData API error: Error message" in str(excinfo.value)

    def test_search_idata_knowledge_base_missing_data_key(self, idata_tool: IdataSearchTool):
        """Test search with missing 'data' key in response"""
        mock_response = MagicMock()
        mock_response.json.return_value = {"code": "1", "msg": "success"}
        mock_response.raise_for_status = MagicMock()
        idata_tool._mock_http_client.post.return_value = mock_response

        payload = {"userId": "test_user_id", "question": "test query"}

        with pytest.raises(Exception) as excinfo:
            idata_tool._search_idata_knowledge_base(payload)

        assert "Unexpected iData API response format: missing 'data' key" in str(excinfo.value)

    def test_search_idata_knowledge_base_missing_retrieval_data_key(self, idata_tool: IdataSearchTool):
        """Test search with missing 'retrievalData' key in response"""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "code": "1",
            "data": {}
        }
        mock_response.raise_for_status = MagicMock()
        idata_tool._mock_http_client.post.return_value = mock_response

        payload = {"userId": "test_user_id", "question": "test query"}

        with pytest.raises(Exception) as excinfo:
            idata_tool._search_idata_knowledge_base(payload)

        assert "Unexpected iData API response format: missing 'retrievalData' key" in str(excinfo.value)


class TestForward:
    """Test forward method"""

    def _setup_success_flow(self, tool: IdataSearchTool, chunks=None):
        """Helper to set up successful search flow"""
        search_response = _build_search_response(chunks=chunks)
        mock_response = MagicMock()
        mock_response.json.return_value = search_response
        mock_response.raise_for_status = MagicMock()
        tool._mock_http_client.post.return_value = mock_response

    def test_forward_no_observer(self, mock_observer: MessageObserver):
        """Test forward without observer"""
        with patch("sdk.nexent.core.tools.idata_search_tool.http_client_manager") as mock_manager:
            mock_client = MagicMock()
            mock_manager.get_sync_client.return_value = mock_client

            tool = IdataSearchTool(
                server_url="https://api.idata.example.com",
                api_key="test_api_key",
                user_id="test_user_id",
                knowledge_space_id="test_knowledge_space_id",
                dataset_ids='["kb1"]',
                rerank_model_id="test_rerank_model_id",
                observer=None,
            )
            tool._mock_http_client = mock_client

            search_response = _build_search_response(chunks=[{
                "documentId": "doc1",
                "documentName": "doc1.txt",
                "content": "content",
                "datasetId": "kb1",
                "createTime": 1609459200000,
                "reRankScore": 0.9,
                "vsScore": 0.8,
                "esScore": 0.7,
                "title": "Doc 1"
            }])

            mock_response = MagicMock()
            mock_response.json.return_value = search_response
            mock_response.raise_for_status = MagicMock()
            tool._mock_http_client.post.return_value = mock_response

            result_json = tool.forward("query")
            results = json.loads(result_json)
            assert len(results) == 1

    def test_forward_no_retrieval_data(self, idata_tool: IdataSearchTool):
        """Test forward with no retrieval data"""
        search_response = {
            "code": "1",
            "data": {
                "retrievalData": []
            }
        }
        mock_response = MagicMock()
        mock_response.json.return_value = search_response
        mock_response.raise_for_status = MagicMock()
        idata_tool._mock_http_client.post.return_value = mock_response

        with pytest.raises(Exception) as excinfo:
            idata_tool.forward("test query")

        assert "No results found!" in str(excinfo.value)

    def test_forward_no_chunks(self, idata_tool: IdataSearchTool):
        """Test forward with no chunks in retrieval data"""
        search_response = {
            "code": "1",
            "data": {
                "retrievalData": [{"chunks": []}]
            }
        }
        mock_response = MagicMock()
        mock_response.json.return_value = search_response
        mock_response.raise_for_status = MagicMock()
        idata_tool._mock_http_client.post.return_value = mock_response

        with pytest.raises(Exception) as excinfo:
            idata_tool.forward("test query")

        assert "No chunks found in search results!" in str(excinfo.value)

    def test_forward_chunk_with_invalid_create_time(self, idata_tool: IdataSearchTool):
        """Test forward with invalid create_time that causes exception"""
        chunks = [{
            "documentId": "doc1",
            "documentName": "document1.txt",
            "content": "content",
            "datasetId": "kb1",
            "createTime": "invalid",  # Invalid timestamp
            "reRankScore": 0.9,
            "vsScore": 0.8,
            "esScore": 0.7,
            "title": "Doc 1"
        }]
        self._setup_success_flow(idata_tool, chunks=chunks)

        result_json = idata_tool.forward("test query")
        results = json.loads(result_json)

        # Verify result structure (to_model_dict only returns title, text, index)
        assert results[0]["title"] == "Doc 1"
        assert results[0]["text"] == "content"

        # Verify published_date is empty in the detailed search content sent to observer
        call_args_list = idata_tool.observer.add_message.call_args_list
        search_content_call = None
        for call in call_args_list:
            if len(call[0]) >= 3 and call[0][1] == ProcessType.SEARCH_CONTENT:
                search_content_call = call
                break

        if search_content_call:
            search_content_data = json.loads(search_content_call[0][2])
            # Should handle exception gracefully and set empty published_date
            assert search_content_data[0]["published_date"] == ""

    def test_forward_search_api_error(self, idata_tool: IdataSearchTool):
        """Test forward when search API raises error"""
        idata_tool._mock_http_client.post.side_effect = httpx.RequestError(
            "API error", request=MagicMock()
        )

        with pytest.raises(Exception) as excinfo:
            idata_tool.forward("test query")

        assert "Error searching iData knowledge base" in str(excinfo.value)
        assert "iData API request failed" in str(excinfo.value)

    def test_forward_chunk_with_missing_chunk_fields(self, idata_tool: IdataSearchTool):
        """Test forward with minimal chunk data (missing optional fields)"""
        chunks = [{
            "documentId": "doc1",
            "content": "content",
            # Missing most fields
        }]
        self._setup_success_flow(idata_tool, chunks=chunks)

        result_json = idata_tool.forward("test query")
        results = json.loads(result_json)

        assert len(results) == 1
        assert results[0]["text"] == "content"
        assert results[0]["title"] == ""  # Empty document_name

        # Verify detailed fields in the search content sent to observer
        call_args_list = idata_tool.observer.add_message.call_args_list
        search_content_call = None
        for call in call_args_list:
            if len(call[0]) >= 3 and call[0][1] == ProcessType.SEARCH_CONTENT:
                search_content_call = call
                break

        if search_content_call:
            search_content_data = json.loads(search_content_call[0][2])
            detail_result = search_content_data[0]
            assert detail_result["filename"] == ""
            assert detail_result["score"] is None  # Missing reRankScore

    def test_forward_handles_exception_in_datetime_conversion(self, idata_tool: IdataSearchTool):
        """Test forward handles exception during datetime conversion gracefully"""
        # Use a createTime value that will cause an exception when converting
        # Using a very large timestamp that exceeds the valid range for datetime.fromtimestamp
        # This will cause an OSError or ValueError on most systems
        chunks = [{
            "documentId": "doc1",
            "documentName": "document1.txt",
            "content": "content",
            "datasetId": "kb1",
            "createTime": 999999999999999999,  # Extremely large timestamp that will cause conversion error
            "reRankScore": 0.9,
            "vsScore": 0.8,
            "esScore": 0.7,
            "title": "Doc 1"
        }]
        self._setup_success_flow(idata_tool, chunks=chunks)

        result_json = idata_tool.forward("test query")
        results = json.loads(result_json)

        # Verify result structure (to_model_dict only returns title, text, index)
        assert results[0]["title"] == "Doc 1"
        assert results[0]["text"] == "content"

        # Verify published_date is empty in the detailed search content sent to observer
        # The exception during datetime conversion should be caught and result in empty published_date
        call_args_list = idata_tool.observer.add_message.call_args_list
        search_content_call = None
        for call in call_args_list:
            if len(call[0]) >= 3 and call[0][1] == ProcessType.SEARCH_CONTENT:
                search_content_call = call
                break

        if search_content_call:
            search_content_data = json.loads(search_content_call[0][2])
            # Should handle exception and set empty published_date
            assert search_content_data[0]["published_date"] == ""
