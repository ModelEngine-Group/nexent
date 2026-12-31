# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from typing import List
from unittest.mock import ANY, MagicMock, call

import pytest
from pytest_mock import MockFixture

from sdk.nexent.core.tools.datamate_search_tool import DataMateSearchTool
from sdk.nexent.core.utils.observer import MessageObserver, ProcessType

@pytest.fixture
def mock_observer() -> MessageObserver:
    observer = MagicMock(spec=MessageObserver)
    observer.lang = "en"
    return observer


@pytest.fixture
def datamate_tool(mock_observer: MessageObserver) -> DataMateSearchTool:
    tool = DataMateSearchTool(
        server_url="http://127.0.0.1:8080",
        observer=mock_observer,
        index_names=["kb1"],
        top_k=2,
        threshold=0.5,
        rerank=False,
    )
    return tool


@pytest.fixture
def datamate_tool_https(mock_observer: MessageObserver) -> DataMateSearchTool:
    tool = DataMateSearchTool(
        server_url="https://127.0.0.1:8443",
        verify_ssl=False,
        observer=mock_observer,
    )
    return tool


def _build_kb_list(ids: List[str]):
    return [{"id": kb_id, "chunkCount": 1} for kb_id in ids]


def _build_search_results(kb_id: str, count: int = 2):
    return [
        {
            "entity": {
                "id": f"file-{i}",
                "text": f"content-{i}",
                "createTime": "2024-01-01T00:00:00Z",
                "score": 0.9 - i * 0.1,
                "metadata": json.dumps(
                    {
                        "file_name": f"file-{i}.txt",
                        "absolute_directory_path": f"/data/{kb_id}",
                        "original_file_id": f"orig-{i}",
                    }
                ),
                "scoreDetails": {"raw": 0.8},
            }
        }
        for i in range(count)
    ]


class TestDataMateSearchToolInit:
    def test_init_invalid_server_url(self, mock_observer: MessageObserver):
        """Test invalid server_url parameters"""
        # Test empty URL
        with pytest.raises(ValueError) as excinfo:
            DataMateSearchTool(server_url="", observer=mock_observer)
        assert "server_url is required" in str(excinfo.value)

        # Test URL without protocol
        with pytest.raises(ValueError) as excinfo:
            DataMateSearchTool(server_url="127.0.0.1:8080",
                               observer=mock_observer)
        assert "server_url must include protocol" in str(excinfo.value)

        # Test invalid URL format
        with pytest.raises(ValueError) as excinfo:
            DataMateSearchTool(server_url="http://", observer=mock_observer)
        assert "Invalid server_url format" in str(excinfo.value)


class TestHelperMethods:
    @pytest.mark.parametrize(
        "metadata_raw, expected",
        [
            (None, {}),
            ({"a": 1}, {"a": 1}),
            ('{"b": 2}', {"b": 2}),
            ("not-json", {}),
        ],
    )
    def test_parse_metadata(self, datamate_tool: DataMateSearchTool, metadata_raw, expected):
        result = datamate_tool._parse_metadata(metadata_raw)
        assert result == expected

    @pytest.mark.parametrize(
        "path, expected",
        [
            ("", ""),
            ("/single", "single"),
            ("/a/b/c", "c"),
            ("////", ""),
            ("/a/b/c/d/", "d"),
            ("no-leading-slash", "no-leading-slash"),
            # After filtering empty segments, last is "slashes"
            ("///multiple///slashes///", "slashes"),
        ],
    )
    def test_extract_dataset_id(self, datamate_tool: DataMateSearchTool, path, expected):
        assert datamate_tool._extract_dataset_id(path) == expected


class TestForward:
    def test_forward_no_observer(self, mocker: MockFixture):
        tool = DataMateSearchTool(
            server_url="http://127.0.0.1:8080", observer=None, index_names=["kb1"], rerank=False)

        # Mock the hybrid_search method to return search results
        mock_hybrid_search = mocker.patch.object(
            tool.datamate_core, 'hybrid_search')
        mock_hybrid_search.return_value = _build_search_results("kb1", count=1)

        # Mock the build_file_download_url method
        mock_build_url = mocker.patch.object(
            tool.datamate_core.client, 'build_file_download_url')
        mock_build_url.return_value = "http://dl/kb1/file-1"

        result_json = tool.forward("query")
        assert len(json.loads(result_json)) == 1

    def test_forward_no_knowledge_bases(self, datamate_tool: DataMateSearchTool, mocker: MockFixture):
        # Mock the hybrid_search method
        mock_hybrid_search = mocker.patch.object(
            datamate_tool.datamate_core, 'hybrid_search')

        # Set empty index_names to trigger the no knowledge base case
        datamate_tool.index_names = []

        result = datamate_tool.forward("query")
        assert result == json.dumps(
            "No knowledge base selected. No relevant information found.", ensure_ascii=False)
        mock_hybrid_search.assert_not_called()

    def test_forward_no_results(self, datamate_tool: DataMateSearchTool, mocker: MockFixture):
        # Mock the hybrid_search method to return empty results
        mock_hybrid_search = mocker.patch.object(
            datamate_tool.datamate_core, 'hybrid_search')
        mock_hybrid_search.return_value = []

        with pytest.raises(Exception) as excinfo:
            datamate_tool.forward("query")

        assert "No results found! Try a less restrictive/shorter query." in str(
            excinfo.value)

    def test_forward_wrapped_error(self, datamate_tool: DataMateSearchTool, mocker: MockFixture):
        # Mock the hybrid_search method to raise an error
        mock_hybrid_search = mocker.patch.object(
            datamate_tool.datamate_core, 'hybrid_search')
        mock_hybrid_search.side_effect = RuntimeError("low level error")

        with pytest.raises(Exception) as excinfo:
            datamate_tool.forward("query")

        msg = str(excinfo.value)
        assert "Error during DataMate knowledge base search" in msg
        assert "low level error" in msg

class TestDataMateSearchToolURL:
    """Test URL-based initialization for DataMateSearchTool"""

    def test_url_default_ports(self, mock_observer: MessageObserver):
        """Test URLs with default ports"""
        # HTTPS default port
        tool_https = DataMateSearchTool(
            server_url="https://example.com",
            observer=mock_observer,
        )
        assert tool_https.server_port == 443
        assert tool_https.server_base_url == "https://example.com:443"

        # HTTP default port
        tool_http = DataMateSearchTool(
            server_url="http://example.com",
            observer=mock_observer,
        )
        assert tool_http.server_port == 80
        assert tool_http.server_base_url == "http://example.com:80"

class TestDataMateSearchToolRerank:
    """Tests for DataMateSearchTool rerank functionality."""

    def test_forward_with_rerank_enabled(self, mock_observer: MessageObserver, mocker: MockFixture):
        """Test forward method when rerank is enabled and model is provided."""
        # Create tool first
        mock_rerank_model = MagicMock()
        mock_rerank_model.rerank.return_value = [
            {"index": 1, "relevance_score": 0.95, "document": "content 2"},
            {"index": 0, "relevance_score": 0.85, "document": "content 1"},
        ]

        tool = DataMateSearchTool(
            server_url="http://127.0.0.1:8080",
            index_names=["kb1"],
            top_k=3,
            rerank=True,
            rerank_model_name="gte-rerank-v2",
            rerank_model=mock_rerank_model,
            observer=mock_observer,
        )

        # Mock hybrid_search method on the tool instance
        mocker.patch.object(
            tool.datamate_core, 'hybrid_search',
            return_value=[
                {"entity": {"text": "content 1", "score": 0.9}},
                {"entity": {"text": "content 2", "score": 0.8}},
            ]
        )

        # Mock build_file_download_url
        mocker.patch.object(
            tool.datamate_core.client, 'build_file_download_url',
            return_value="http://dl/kb1/file"
        )

        result_json = tool.forward("test query")
        results = json.loads(result_json)

        # Verify rerank was called - smolagents Tool passes explicit values correctly
        mock_rerank_model.rerank.assert_called_once()
        call_args = mock_rerank_model.rerank.call_args
        assert call_args[1]["query"] == "test query"
        assert len(call_args[1]["documents"]) == 2

    def test_forward_rerank_error_continues(self, mock_observer: MessageObserver, mocker: MockFixture):
        """Test that forward continues when rerank raises an exception."""
        # Create mock rerank model that raises exception
        mock_rerank_model = MagicMock()
        mock_rerank_model.rerank.side_effect = Exception("Rerank API error")

        tool = DataMateSearchTool(
            server_url="http://127.0.0.1:8080",
            index_names=["kb1"],
            top_k=3,
            rerank=True,
            rerank_model=mock_rerank_model,
            observer=mock_observer,
        )

        # Mock hybrid_search method on the tool instance
        mocker.patch.object(
            tool.datamate_core, 'hybrid_search',
            return_value=[
                {"entity": {"text": "content 1", "score": 0.9}},
            ]
        )

        # Mock build_file_download_url
        mocker.patch.object(
            tool.datamate_core.client, 'build_file_download_url',
            return_value="http://dl/kb1/file"
        )

        result_json = tool.forward("test query")
        results = json.loads(result_json)

        # Should still return results despite rerank error
        assert len(results) > 0

        # Should not raise, should continue with original results
        result_json = tool.forward("test query")
        assert result_json is not None


class TestDataMateSearchToolEdgeCases:
    """Tests for edge cases and partial coverage scenarios."""

    def test_verify_ssl_default_for_https(self, mock_observer: MessageObserver):
        """Test that verify_ssl defaults correctly for HTTPS URLs when not specified."""
        # When verify_ssl is None and use_https is True, verify_ssl should be False
        tool = DataMateSearchTool(
            server_url="https://datamate.example.com:8443",
            verify_ssl=None,  # Not specified - should default based on protocol
            observer=mock_observer,
        )

        # For HTTPS, default should be False (for self-signed certificates)
        assert tool.verify_ssl is False
