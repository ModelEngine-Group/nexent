# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Unit tests for Dify Service Layer.

Tests the fetch_dify_datasets_impl function which handles API calls to Dify
for knowledge base operations.
"""
import json
import pytest
from unittest.mock import MagicMock, patch
import httpx

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException


def _create_mock_client(mock_response):
    """
    Create a properly configured mock client that works with the HttpClientManager.

    The http_client_manager.get_sync_client() returns a client instance directly.
    """
    mock_client = MagicMock()
    mock_client.get.return_value = mock_response
    return mock_client


class TestFetchDifyDatasetsImpl:
    """Test class for fetch_dify_datasets_impl function."""

    def test_fetch_dify_datasets_impl_success_single_dataset(self):
        """Test successful fetching of a single dataset from Dify API."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "data": [
                {
                    "id": "ds-123",
                    "name": "Test Knowledge Base",
                    "document_count": 10,
                    "created_at": 1704067200,
                    "updated_at": 1704153600,
                    "embedding_available": True,
                    "embedding_model": "text-embedding-3-small"
                }
            ]
        }
        mock_response.raise_for_status = MagicMock()

        mock_client = _create_mock_client(mock_response)

        with patch('management.services.knowledge_base.providers.dify.http_client_manager') as mock_manager:
            mock_manager.get_sync_client.return_value = mock_client

            from management.services.knowledge_base.providers.dify import fetch_dify_datasets_impl

            result = fetch_dify_datasets_impl(
                dify_api_base="https://dify.example.com",
                api_key="test-api-key"
            )

        # Verify structure
        assert result["count"] == 1
        assert len(result["indices"]) == 1
        assert result["indices"][0] == "ds-123"
        assert len(result["indices_info"]) == 1

        # Verify indices_info content
        info = result["indices_info"][0]
        assert info["name"] == "ds-123"
        assert info["display_name"] == "Test Knowledge Base"
        assert info["stats"]["base_info"]["doc_count"] == 10
        assert info["stats"]["base_info"]["process_source"] == "Dify"
        assert info["stats"]["base_info"]["embedding_model"] == "text-embedding-3-small"
        assert result["pagination"]["embedding_available"] is True

    def test_fetch_dify_datasets_impl_invalid_api_base_not_string(self):
        """Test AppException when dify_api_base is not a string."""
        from management.services.knowledge_base.providers.dify import fetch_dify_datasets_impl

        with pytest.raises(Exception) as excinfo:
            fetch_dify_datasets_impl(
                dify_api_base=12345,
                api_key="test-api-key"
            )

        assert hasattr(excinfo.value, 'error_code')
        assert excinfo.value.error_code.value == ErrorCode.DIFY_CONFIG_INVALID.value

    def test_fetch_dify_datasets_impl_invalid_api_key_not_string(self):
        """Test AppException when api_key is not a string."""
        from management.services.knowledge_base.providers.dify import fetch_dify_datasets_impl

        with pytest.raises(Exception) as excinfo:
            fetch_dify_datasets_impl(
                dify_api_base="https://dify.example.com",
                api_key=[]  # list is not a string
            )

        assert hasattr(excinfo.value, 'error_code')
        assert excinfo.value.error_code.value == ErrorCode.DIFY_CONFIG_INVALID.value

    def test_fetch_dify_datasets_impl_http_error(self):
        """Test handling of HTTP status errors from Dify API."""
        mock_response = MagicMock()
        mock_response.raise_for_status.side_effect = httpx.HTTPStatusError(
            "404 Not Found",
            request=MagicMock(),
            response=MagicMock(status_code=404)
        )
        mock_response.json = MagicMock()  # Should not be called

        mock_client = _create_mock_client(mock_response)

        with patch('management.services.knowledge_base.providers.dify.http_client_manager') as mock_manager:
            mock_manager.get_sync_client.return_value = mock_client

            from management.services.knowledge_base.providers.dify import fetch_dify_datasets_impl

            with pytest.raises(Exception) as excinfo:
                fetch_dify_datasets_impl(
                    dify_api_base="https://dify.example.com",
                    api_key="test-api-key"
                )

            assert "Dify API HTTP error" in str(excinfo.value)

    def test_fetch_dify_datasets_impl_request_error(self):
        """Test handling of request errors (connection issues)."""
        mock_request_error = httpx.RequestError(
            "Connection failed", request=MagicMock())

        mock_client = MagicMock()
        mock_client.get.side_effect = mock_request_error

        with patch('management.services.knowledge_base.providers.dify.http_client_manager') as mock_manager:
            mock_manager.get_sync_client.return_value = mock_client

            from management.services.knowledge_base.providers.dify import fetch_dify_datasets_impl

            with pytest.raises(Exception) as excinfo:
                fetch_dify_datasets_impl(
                    dify_api_base="https://dify.example.com",
                    api_key="test-api-key"
                )

            assert "Dify API request failed" in str(excinfo.value)

    def test_fetch_dify_datasets_impl_json_decode_error(self):
        """Test handling of invalid JSON response from Dify API."""
        mock_response = MagicMock()
        mock_response.json.side_effect = json.JSONDecodeError(
            "Invalid JSON", "", 0)
        mock_response.raise_for_status = MagicMock()

        mock_client = _create_mock_client(mock_response)

        with patch('management.services.knowledge_base.providers.dify.http_client_manager') as mock_manager:
            mock_manager.get_sync_client.return_value = mock_client

            from management.services.knowledge_base.providers.dify import fetch_dify_datasets_impl

            with pytest.raises(Exception) as excinfo:
                fetch_dify_datasets_impl(
                    dify_api_base="https://dify.example.com",
                    api_key="test-api-key"
                )

            assert "Failed to parse Dify API response" in str(excinfo.value)

    def test_fetch_dify_datasets_impl_dataset_without_id(self):
        """Test that datasets without ID are skipped."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "data": [
                {
                    "id": "",  # Empty ID should be skipped
                    "name": "Invalid Dataset"
                },
                {
                    "id": "ds-valid",
                    "name": "Valid Dataset",
                    "document_count": 5
                }
            ]
        }
        mock_response.raise_for_status = MagicMock()

        mock_client = _create_mock_client(mock_response)

        with patch('management.services.knowledge_base.providers.dify.http_client_manager') as mock_manager:
            mock_manager.get_sync_client.return_value = mock_client

            from management.services.knowledge_base.providers.dify import fetch_dify_datasets_impl

            result = fetch_dify_datasets_impl(
                dify_api_base="https://dify.example.com",
                api_key="test-api-key"
            )

        assert result["count"] == 1
        assert result["indices"] == ["ds-valid"]
        assert result["indices_info"][0]["display_name"] == "Valid Dataset"

    def test_fetch_dify_datasets_impl_url_v1_suffix_with_port(self):
        """Test /v1 suffix removal with port number in URL.

        E.g., "https://api.dify.ai:8080/v1" -> "https://api.dify.ai:8080"
        """
        mock_response = MagicMock()
        mock_response.json.return_value = {"data": []}
        mock_response.raise_for_status = MagicMock()

        mock_client = _create_mock_client(mock_response)

        with patch('management.services.knowledge_base.providers.dify.http_client_manager') as mock_manager:
            mock_manager.get_sync_client.return_value = mock_client

            from management.services.knowledge_base.providers.dify import fetch_dify_datasets_impl

            fetch_dify_datasets_impl(
                dify_api_base="https://api.dify.ai:8080/v1",
                api_key="test-api-key"
            )

        mock_client.get.assert_called_once()
        called_url = mock_client.get.call_args[0][0]
        assert called_url == "https://api.dify.ai:8080/v1/datasets"
        assert "/v1/v1" not in called_url

    def test_fetch_dify_datasets_impl_url_without_protocol(self):
        """Test ValueError when dify_api_base doesn't start with http:// or https://."""
        from management.services.knowledge_base.providers.dify import fetch_dify_datasets_impl

        with pytest.raises(Exception) as excinfo:
            fetch_dify_datasets_impl(
                dify_api_base="dify.example.com",
                api_key="test-api-key"
            )

        assert "must start with http:// or https://" in str(excinfo.value)

    def test_fetch_dify_datasets_impl_http_401_auth_error(self):
        """Test that HTTP 401 maps to DIFY_AUTH_ERROR."""
        mock_response = MagicMock()
        # Create a proper mock response object with status_code as a real integer
        mock_response.raise_for_status.side_effect = httpx.HTTPStatusError(
            "401 Unauthorized",
            request=MagicMock(),
            response=type('MockResponse', (), {'status_code': 401})()
        )

        mock_client = _create_mock_client(mock_response)

        with patch('management.services.knowledge_base.providers.dify.http_client_manager') as mock_manager:
            mock_manager.get_sync_client.return_value = mock_client

            from management.services.knowledge_base.providers.dify import fetch_dify_datasets_impl

            # Catch Exception and verify it's an AppException with DIFY_AUTH_ERROR
            with pytest.raises(Exception) as excinfo:
                fetch_dify_datasets_impl(
                    dify_api_base="https://dify.example.com",
                    api_key="test-api-key"
                )

            assert hasattr(excinfo.value, 'error_code')
            assert excinfo.value.error_code.value == ErrorCode.DIFY_AUTH_ERROR.value

    def test_fetch_dify_datasets_impl_http_403_auth_error(self):
        """Test that HTTP 403 maps to DIFY_AUTH_ERROR."""
        mock_response = MagicMock()
        mock_response.raise_for_status.side_effect = httpx.HTTPStatusError(
            "403 Forbidden",
            request=MagicMock(),
            response=type('MockResponse', (), {'status_code': 403})()
        )

        mock_client = _create_mock_client(mock_response)

        with patch('management.services.knowledge_base.providers.dify.http_client_manager') as mock_manager:
            mock_manager.get_sync_client.return_value = mock_client

            from management.services.knowledge_base.providers.dify import fetch_dify_datasets_impl

            with pytest.raises(Exception) as excinfo:
                fetch_dify_datasets_impl(
                    dify_api_base="https://dify.example.com",
                    api_key="test-api-key"
                )

            assert hasattr(excinfo.value, 'error_code')
            assert excinfo.value.error_code.value == ErrorCode.DIFY_AUTH_ERROR.value

    def test_fetch_dify_datasets_impl_http_429_rate_limit(self):
        """Test that HTTP 429 maps to DIFY_RATE_LIMIT."""
        mock_response = MagicMock()
        mock_response.raise_for_status.side_effect = httpx.HTTPStatusError(
            "429 Too Many Requests",
            request=MagicMock(),
            response=type('MockResponse', (), {'status_code': 429})()
        )

        mock_client = _create_mock_client(mock_response)

        with patch('management.services.knowledge_base.providers.dify.http_client_manager') as mock_manager:
            mock_manager.get_sync_client.return_value = mock_client

            from management.services.knowledge_base.providers.dify import fetch_dify_datasets_impl

            with pytest.raises(Exception) as excinfo:
                fetch_dify_datasets_impl(
                    dify_api_base="https://dify.example.com",
                    api_key="test-api-key"
                )

            assert hasattr(excinfo.value, 'error_code')
            assert excinfo.value.error_code.value == ErrorCode.DIFY_RATE_LIMIT.value
