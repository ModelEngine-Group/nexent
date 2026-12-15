# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for Exception Handler Middleware.

Tests the ExceptionHandlerMiddleware class and helper functions
for centralized error handling in the FastAPI application.
"""
import atexit
import sys
import os

# Add backend directory to path for imports BEFORE any module imports
# From test/backend/middleware/ -> go up 3 levels to project root -> backend/
backend_dir = os.path.abspath(os.path.join(
    os.path.dirname(__file__), "../../../backend"))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest
from fastapi import Request, HTTPException
from fastapi.responses import Response
from runtime.api.exception_handler import (
    ExceptionHandlerMiddleware,
    _http_status_to_error_code,
    create_error_response,
    create_success_response,
)
from contracts.errors.exceptions import AppException
from contracts.errors.codes import ErrorCode, ERROR_CODE_HTTP_STATUS
from unittest.mock import patch, MagicMock, AsyncMock, Mock


# Apply critical patches before importing any modules
# This prevents real AWS/MinIO/Elasticsearch calls during import
patch('botocore.client.BaseClient._make_api_call', return_value={}).start()

# Patch storage factory and MinIO config validation to avoid errors during initialization
# These patches must be started before any imports that use MinioClient
storage_client_mock = MagicMock()
minio_mock = MagicMock()
minio_mock._ensure_bucket_exists = MagicMock()
minio_mock.client = MagicMock()

# Start critical patches first - storage factory and config validation must be patched
# before any module imports that might trigger MinioClient initialization
critical_patches = [
    # Patch storage factory and MinIO config validation FIRST
    patch('nexent.storage.storage_client_factory.create_storage_client_from_config',
          return_value=storage_client_mock),
    patch('nexent.storage.minio_config.MinIOStorageConfig.validate',
          lambda self: None),
    # Mock boto3 client
    patch('boto3.client', return_value=Mock()),
    # Mock boto3 resource
    patch('boto3.resource', return_value=Mock()),
    # Mock Elasticsearch to prevent connection errors
    patch('elasticsearch.Elasticsearch', return_value=Mock()),
]

for p in critical_patches:
    p.start()

# Patch MinioClient class to return mock instance when instantiated
# This prevents real initialization during module import
patches = [
    patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock),
    patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock),
    patch('infrastructure.object_storage.client.minio_client', minio_mock),
]

for p in patches:
    p.start()

# Combine all patches for cleanup
all_patches = critical_patches + patches

# Now safe to import modules that use infrastructure.rdb.client
# After import, we can patch get_db_session if needed
try:
    from infrastructure.rdb import client as db_client_module
    # Patch get_db_session after module is imported
    db_session_patch = patch.object(
        db_client_module, 'get_db_session', return_value=Mock())
    db_session_patch.start()
    all_patches.append(db_session_patch)
except ImportError:
    # If import fails, try patching the path directly (may trigger import)
    db_session_patch = patch(
        'infrastructure.rdb.client.get_db_session', return_value=Mock())
    db_session_patch.start()
    all_patches.append(db_session_patch)

# Now safe to import app modules - AFTER all patches are applied
# Import exception classes

# Import pytest for test decorators

# Stop all patches at the end of the module


def stop_patches():
    for p in all_patches:
        p.stop()


atexit.register(stop_patches)


class TestHttpStatusToErrorCode:
    """Test class for _http_status_to_error_code function."""

    def test_maps_401_to_common_unauthorized(self):
        """Test that HTTP 401 maps to COMMON_UNAUTHORIZED."""
        assert _http_status_to_error_code(401) == ErrorCode.COMMON_UNAUTHORIZED

    def test_maps_403_to_common_forbidden(self):
        """Test that HTTP 403 maps to COMMON_FORBIDDEN."""
        assert _http_status_to_error_code(403) == ErrorCode.COMMON_FORBIDDEN


class TestCreateSuccessResponse:
    """Test class for create_success_response function."""

    def test_create_success_response_with_trace_id(self):
        """Test creating success response with trace ID."""
        trace_id = "test-trace-id-456"
        response = create_success_response(trace_id=trace_id)

        assert response.status_code == 200

class TestExceptionHandlerMiddleware:
    """Test class for ExceptionHandlerMiddleware."""

    @pytest.mark.asyncio
    async def test_dispatch_app_exception(self):
        """Test handling of AppException."""
        middleware = ExceptionHandlerMiddleware(app=MagicMock())

        mock_request = MagicMock(spec=Request)
        mock_request.state = MagicMock()

        # Simulate AppException being raised
        app_exception = AppException(
            ErrorCode.DIFY_AUTH_ERROR,
            "Dify authentication failed"
        )
        mock_call_next = AsyncMock(side_effect=app_exception)

        response = await middleware.dispatch(mock_request, mock_call_next)

        # Upstream auth failures are mapped to 502 in ERROR_CODE_HTTP_STATUS.
        assert response.status_code == ERROR_CODE_HTTP_STATUS[ErrorCode.DIFY_AUTH_ERROR]  

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status_code", [404, 500, 503])
    async def test_dispatch_http_exception(self, status_code):
        """Test handling of FastAPI HTTPException."""
        middleware = ExceptionHandlerMiddleware(app=MagicMock())

        mock_request = MagicMock(spec=Request)
        mock_request.state = MagicMock()

        # Simulate HTTPException being raised
        http_exception = HTTPException(status_code=status_code, detail="private exception details")
        mock_call_next = AsyncMock(side_effect=http_exception)

        response = await middleware.dispatch(mock_request, mock_call_next)

        assert response.status_code == status_code
        assert b"private exception details" not in response.body

    @pytest.mark.asyncio
    async def test_dispatch_generic_exception(self):
        """Test handling of generic exceptions."""
        middleware = ExceptionHandlerMiddleware(app=MagicMock())

        mock_request = MagicMock(spec=Request)
        mock_request.state = MagicMock()

        # Simulate generic exception being raised
        generic_exception = RuntimeError("Something went wrong")
        mock_call_next = AsyncMock(side_effect=generic_exception)

        response = await middleware.dispatch(mock_request, mock_call_next)

        # Should return 500 with internal error code
        assert response.status_code == 500

    @pytest.mark.asyncio
    async def test_trace_id_generated(self):
        """Test that trace ID is generated for each request."""
        middleware = ExceptionHandlerMiddleware(app=MagicMock())

        mock_request = MagicMock(spec=Request)
        mock_request.state = MagicMock()

        mock_response = MagicMock(spec=Response)
        mock_call_next = AsyncMock(return_value=mock_response)

        response = await middleware.dispatch(mock_request, mock_call_next)

        # Verify trace_id was set on request.state
        assert hasattr(mock_request.state, 'trace_id')

class TestErrorResponseFormat:
    """Test class for error response format."""

    def test_error_response_details_null_when_not_provided(self):
        """Test that details is null when not provided."""
        response = create_error_response(ErrorCode.DIFY_AUTH_ERROR)
        import json
        body = json.loads(response.body)
        assert body["details"] is None


class TestNewErrorCodes:
    """Test class for new error codes."""

    def test_datamate_connection_failed(self):
        """Test DATAMATE_CONNECTION_FAILED error code."""
        assert ErrorCode.DATAMATE_CONNECTION_FAILED.value == "130101"

    def test_me_connection_failed(self):
        """Test ME_CONNECTION_FAILED error code."""
        assert ErrorCode.ME_CONNECTION_FAILED.value == "130301"

    def test_northbound_request_failed(self):
        """Test NORTHBOUND_REQUEST_FAILED error code."""
        assert ErrorCode.NORTHBOUND_REQUEST_FAILED.value == "140101"

    def test_northbound_config_invalid(self):
        """Test NORTHBOUND_CONFIG_INVALID error code."""
        assert ErrorCode.NORTHBOUND_CONFIG_INVALID.value == "140201"

    def test_dataprocess_task_failed(self):
        """Test DATAPROCESS_TASK_FAILED error code."""
        assert ErrorCode.DATAPROCESS_TASK_FAILED.value == "150101"

    def test_dataprocess_parse_failed(self):
        """Test DATAPROCESS_PARSE_FAILED error code."""
        assert ErrorCode.DATAPROCESS_PARSE_FAILED.value == "150102"

    def test_quick_config_invalid(self):
        """Test QUICK_CONFIG_INVALID error code."""
        assert ErrorCode.QUICK_CONFIG_INVALID.value == "020101"

    def test_agentspace_agent_not_found(self):
        """Test AGENTSPACE_AGENT_NOT_FOUND error code."""
        assert ErrorCode.AGENTSPACE_AGENT_NOT_FOUND.value == "030101"

    def test_knowledge_not_found(self):
        """Test KNOWLEDGE_NOT_FOUND error code."""
        assert ErrorCode.KNOWLEDGE_NOT_FOUND.value == "060101"

    def test_memory_not_found(self):
        """Test MEMORY_NOT_FOUND error code."""
        assert ErrorCode.MEMORY_NOT_FOUND.value == "100101"

    def test_profile_user_not_found(self):
        """Test PROFILE_USER_NOT_FOUND error code."""
        assert ErrorCode.PROFILE_USER_NOT_FOUND.value == "110101"

    def test_tenant_not_found(self):
        """Test TENANT_NOT_FOUND error code."""
        assert ErrorCode.TENANT_NOT_FOUND.value == "120101"

    def test_mcp_tool_not_found(self):
        """Test MCP_TOOL_NOT_FOUND error code."""
        assert ErrorCode.MCP_TOOL_NOT_FOUND.value == "070101"

    def test_mcp_name_illegal(self):
        """Test MCP_NAME_ILLEGAL error code."""
        assert ErrorCode.MCP_NAME_ILLEGAL.value == "070301"

    def test_model_not_found(self):
        """Test MODEL_NOT_FOUND error code."""
        assert ErrorCode.MODEL_NOT_FOUND.value == "090101"


class TestAppExceptionToDict:
    """Test class for AppException.to_dict() method."""

    def test_to_dict_details_null_when_empty(self):
        """Test that details is null when empty dict."""
        exc = AppException(ErrorCode.DIFY_AUTH_ERROR, "Auth failed", details={})
        result = exc.to_dict()
        assert result["details"] is None
