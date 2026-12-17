# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Unit tests for backend/management/api/mcp/remote_mcp.py

Tests all MCP REST API endpoints covering: tools, add, update, delete,
list, healthcheck, port management, enable/disable, and container operations.
"""

import sys
import pytest
import os
import json
import types
import importlib.machinery
from unittest.mock import patch, MagicMock, AsyncMock

import pytest

# Add path for correct imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../backend"))
boto3_module = types.ModuleType("boto3")
boto3_module.client = MagicMock()
boto3_module.resource = MagicMock()
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
sys.modules['boto3'] = boto3_module
elasticsearch_module = types.ModuleType("elasticsearch")
elasticsearch_module.Elasticsearch = MagicMock()
elasticsearch_module.__spec__ = importlib.machinery.ModuleSpec("elasticsearch", loader=None)
sys.modules['elasticsearch'] = elasticsearch_module

# Patch storage factory and MinIO config validation to avoid errors during initialization
# These patches must be started before any imports that use MinioClient
import services as _services_mod
import types as _types
_mcp_container_svc_stub = _types.ModuleType('management.services.mcp.containers')
_mcp_container_svc_stub.create_container_client_from_config = MagicMock()
_mcp_container_svc_stub.DockerContainerConfig = MagicMock()
_mcp_container_svc_stub.MCPContainerManager = MagicMock()
_services_mod.mcp_container_service = _mcp_container_svc_stub
sys.modules['management.services.mcp.containers'] = _mcp_container_svc_stub

# Pre-register stubs for service modules that remote_mcp_app.py imports at module
# level but whose full import chain pulls in unavailable third-party packages
# (docker SDK, jieba, mcpadapt, …).
sys.modules['management.services.tool.configuration'] = MagicMock()
sys.modules['management.services.file.service'] = MagicMock()
sys.modules['management.services.knowledge_base.service'] = MagicMock()
storage_client_mock = MagicMock()
minio_mock = MagicMock()
minio_mock._ensure_bucket_exists = MagicMock()
minio_mock.client = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config',
      return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate', lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock).start()
patch('infrastructure.object_storage.client.minio_client', minio_mock).start()
patch('elasticsearch.Elasticsearch', return_value=MagicMock()).start()
patch('contracts.constants.environment.ENABLE_UPLOAD_IMAGE', True).start()
patch('management.services.mcp.containers.create_container_client_from_config').start()
patch('management.services.mcp.containers.DockerContainerConfig').start()

from contracts.errors.exceptions import MCPConnectionError, MCPNameIllegal, MCPContainerError, McpNotFoundError, McpValidationError, McpNameConflictError, McpPortConflictError, UnauthorizedError, TenantResourceLimitError, ForbiddenError, ValidationError
from fastapi.testclient import TestClient
from fastapi import FastAPI
from http import HTTPStatus

from permissions.grants import GrantAction
from management.api.mcp.remote_mcp import router
from backend.http.server.app_factory import register_exception_handlers

from management.api.mcp import remote_mcp as remote_app
remote_app.MCPConnectionError = MCPConnectionError
remote_app.MCPNameIllegal = MCPNameIllegal
remote_app.MCPContainerError = MCPContainerError
remote_app.McpNotFoundError = McpNotFoundError
remote_app.McpValidationError = McpValidationError
remote_app.McpNameConflictError = McpNameConflictError
remote_app.McpPortConflictError = McpPortConflictError
remote_app.UnauthorizedError = UnauthorizedError
remote_app.TenantResourceLimitError = TenantResourceLimitError
remote_app.ForbiddenError = ForbiddenError
remote_app.ValidationError = ValidationError

app = FastAPI()
app.include_router(router)
client = TestClient(app)

# The deployed exception handlers shape the error bodies that the grant checks answer.
contract_app = FastAPI()
register_exception_handlers(contract_app)
contract_app.include_router(router)
contract_client = TestClient(contract_app)

AUTH_HEADER = {"Authorization": "Bearer test_token"}
GROUP_GRANT = {"scope": "groups", "items": [{"group_id": 8, "action": "edit"}]}


def patch_grant_checks():
    """Stand in for the grant lookups a record route passes before its own work.

    The caller is an ordinary user who holds the edit grant on the service.
    """
    return patch.multiple(
        remote_app,
        resource_read_tenant=MagicMock(return_value=None),
        load_visible_mcp_record=MagicMock(return_value=({"mcp_id": 1}, GrantAction.EDIT)),
    )


def ordinary_user():
    """The caller is an ordinary user of tenant ``tid``; the inventory view does not apply."""
    return patch.multiple(
        remote_app,
        get_current_user_info=MagicMock(return_value=("uid", "tid", "en")),
        resource_read_tenant=MagicMock(return_value=None),
    )


def inventory_reader():
    """The caller reads the whole resource inventory of tenant ``tid``."""
    return patch.multiple(
        remote_app,
        get_current_user_info=MagicMock(return_value=("uid", "tid", "en")),
        resource_read_tenant=MagicMock(return_value="tid"),
    )


def without_grant():
    """The entry check finds no grant for the caller on the named service."""
    return patch(
        'management.api.mcp.remote_mcp.load_visible_mcp_record',
        side_effect=McpNotFoundError("MCP record not found"),
    )


# ============================================================================
# GET /mcp/tools
# ============================================================================

class TestGetTools:
    """Test GET /mcp/tools"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch_grant_checks()
    @patch('management.api.mcp.remote_mcp.list_mcp_service_tools_by_id')
    def test_get_tools_success(self, mock_list_tools, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_tool = MagicMock()
        mock_tool.model_dump.return_value = {"name": "tool1", "description": "desc"}
        mock_list_tools.return_value = [mock_tool]

        resp = client.get("/mcp/tools?mcp_id=1", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        data = resp.json()
        assert data["status"] == "success"
        assert len(data["tools"]) == 1

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch_grant_checks()
    @patch('management.api.mcp.remote_mcp.list_mcp_service_tools_by_id')
    def test_get_tools_not_found(self, mock_list_tools, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_list_tools.side_effect = McpNotFoundError("not found")

        resp = client.get("/mcp/tools?mcp_id=999", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.NOT_FOUND

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch_grant_checks()
    @patch('management.api.mcp.remote_mcp.list_mcp_service_tools_by_id')
    def test_get_tools_connection_error(self, mock_list_tools, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_list_tools.side_effect = MCPConnectionError("connection failed")

        resp = client.get("/mcp/tools?mcp_id=1", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.SERVICE_UNAVAILABLE


# ============================================================================
# POST /mcp/add
# ============================================================================

class TestAddMcpService:
    """Test POST /mcp/add"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_mcp_service')
    def test_add_success(self, mock_add, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.return_value = 42
        resp = client.post("/mcp/add", json={
            "name": "test-svc", "description": "desc",
            "source": "local", "server_url": "http://srv/mcp",
            "tags": [], "enabled": False,
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert resp.json()["status"] == "success"
        assert resp.json()["mcp_id"] == 42

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_mcp_service')
    def test_add_name_conflict(self, mock_add, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.side_effect = MCPNameIllegal("name exists")
        resp = client.post("/mcp/add", json={
            "name": "dup", "source": "local", "server_url": "http://srv",
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.CONFLICT

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_mcp_service')
    def test_add_validation_error(self, mock_add, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.side_effect = McpValidationError("bad input")
        resp = client.post("/mcp/add", json={
            "name": "x", "source": "local", "server_url": "http://srv",
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.BAD_REQUEST

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_mcp_service')
    def test_add_connection_error_returns_normalized_detail(self, mock_add, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.side_effect = MCPConnectionError("MCP connection timeout")
        resp = client.post("/mcp/add", json={
            "name": "x", "source": "local", "server_url": "http://srv",
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.SERVICE_UNAVAILABLE
        assert resp.json()["detail"] == "MCP connection timeout"

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_mcp_service')
    def test_add_tenant_limit_returns_standard_error(self, mock_add, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.side_effect = TenantResourceLimitError(
            "MCP service tenant limit reached: maximum 1000 MCP services per tenant",
            resource="mcp_services",
            scope="tenant",
            limit=1000,
            current_count=1000,
        )
        limited_app = FastAPI()
        register_exception_handlers(limited_app)
        limited_app.include_router(router)

        resp = TestClient(limited_app).post("/mcp/add", json={
            "name": "over-limit", "source": "local", "server_url": "http://srv",
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.TOO_MANY_REQUESTS
        assert resp.json()["code"] == "120104"
        assert resp.json()["details"] == {
            "resource": "mcp_services",
            "scope": "tenant",
            "limit": 1000,
            "current_count": 1000,
        }

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_container_mcp_service')
    def test_add_from_config_tenant_limit_returns_standard_error(self, mock_add, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.side_effect = TenantResourceLimitError(
            "MCP service tenant limit reached: maximum 1000 MCP services per tenant",
            resource="mcp_services",
            scope="tenant",
            limit=1000,
            current_count=1000,
        )
        limited_app = FastAPI()
        register_exception_handlers(limited_app)
        limited_app.include_router(router)

        resp = TestClient(limited_app).post("/mcp/add-from-config", json={
            "name": "over-limit", "source": "local", "port": 8080,
            "mcp_config": {"mcpServers": {"svc": {"command": "echo"}}},
        }, headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.TOO_MANY_REQUESTS
        assert resp.json()["code"] == "120104"
        assert resp.json()["details"]["limit"] == 1000

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_mcp_service')
    def test_add_with_custom_headers(self, mock_add, mock_auth):
        """Test that custom_headers is passed to add_mcp_service (line 125)."""
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.return_value = 42
        resp = client.post("/mcp/add", json={
            "name": "test-svc", "description": "desc",
            "source": "local", "server_url": "http://srv/mcp",
            "tags": [], "enabled": False,
            "custom_headers": {"X-Custom-Header": "test-value", "X-Api-Key": "secret"},
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert resp.json()["status"] == "success"
        mock_add.assert_called_once()
        call_kwargs = mock_add.call_args[1]
        assert call_kwargs["custom_headers"] == {"X-Custom-Header": "test-value", "X-Api-Key": "secret"}

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_mcp_service')
    def test_add_with_empty_custom_headers(self, mock_add, mock_auth):
        """Test that empty custom_headers is passed correctly (line 125)."""
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.return_value = 42
        resp = client.post("/mcp/add", json={
            "name": "test-svc", "description": "desc",
            "source": "local", "server_url": "http://srv/mcp",
            "tags": [], "enabled": False,
            "custom_headers": {},
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        call_kwargs = mock_add.call_args[1]
        assert call_kwargs["custom_headers"] == {}

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_mcp_service')
    def test_add_with_skip_health_check(self, mock_add, mock_auth):
        """skip_health_check=True is passed to add_mcp_service."""
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.return_value = 42
        resp = client.post("/mcp/add", json={
            "name": "test-svc", "source": "community",
            "server_url": "http://localhost:8080/mcp",
            "market_id": 1,
            "skip_health_check": True,
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        call_kwargs = mock_add.call_args[1]
        assert call_kwargs["skip_health_check"] is True

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_mcp_service')
    def test_add_with_container_port(self, mock_add, mock_auth):
        """container_port is passed to add_mcp_service."""
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.return_value = 42
        resp = client.post("/mcp/add", json={
            "name": "test-svc", "source": "community",
            "server_url": "http://localhost:8080/mcp",
            "container_port": 8080,
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        call_kwargs = mock_add.call_args[1]
        assert call_kwargs["container_port"] == 8080

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_mcp_service')
    def test_add_forwards_ssl_verify(self, mock_add, mock_auth):
        """ssl_verify is forwarded and defaults to enabled."""
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.return_value = 42
        resp = client.post("/mcp/add", json={
            "name": "test-svc", "source": "local",
            "server_url": "http://localhost:8080/mcp",
            "ssl_verify": False,
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        call_kwargs = mock_add.call_args[1]
        assert call_kwargs["ssl_verify"] is False

        resp = client.post("/mcp/add", json={
            "name": "test-svc", "source": "local",
            "server_url": "http://localhost:8080/mcp",
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        call_kwargs = mock_add.call_args[1]
        assert call_kwargs["ssl_verify"] is True


# ============================================================================
# POST /mcp/add-from-config
# ============================================================================

class TestAddFromConfig:
    """Test POST /mcp/add-from-config"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_container_mcp_service')
    def test_add_from_config_success(self, mock_add, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.return_value = {
            "service_name": "svc", "mcp_url": "http://localhost:8080/mcp",
            "container_id": "cid", "container_name": "svc-uid", "host_port": 8080, "mcp_id": 42,
        }
        resp = client.post("/mcp/add-from-config", json={
            "name": "svc", "source": "local", "port": 8080,
            "mcp_config": {"mcpServers": {"svc": {"command": "echo", "args": []}}},
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        data = resp.json()
        assert data["status"] == "success"
        assert data["data"]["container_id"] == "cid"
        assert data["data"]["mcp_id"] == 42

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_container_mcp_service')
    def test_add_from_config_name_conflict(self, mock_add, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.side_effect = McpNameConflictError("name exists")
        resp = client.post("/mcp/add-from-config", json={
            "name": "dup", "source": "local", "port": 8080,
            "mcp_config": {"mcpServers": {"dup": {"command": "echo"}}},
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.CONFLICT

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_container_mcp_service')
    def test_add_from_config_connection_error_returns_normalized_detail(self, mock_add, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.side_effect = MCPConnectionError("MCP protocol or endpoint invalid")
        resp = client.post("/mcp/add-from-config", json={
            "name": "svc", "source": "local", "port": 8080,
            "mcp_config": {"mcpServers": {"svc": {"command": "echo"}}},
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.SERVICE_UNAVAILABLE
        assert resp.json()["detail"] == "MCP protocol or endpoint invalid"

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_container_mcp_service')
    def test_add_from_config_stream_does_not_expose_exception_detail(self, mock_add, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.side_effect = RuntimeError("secret database connection details")

        resp = client.post("/mcp/add-from-config/stream", json={
            "name": "svc", "source": "local", "port": 8080,
            "mcp_config": {"mcpServers": {"svc": {"command": "echo"}}},
        }, headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.OK
        assert "secret database connection details" not in resp.text
        assert '"detail": "Failed to add container MCP service"' in resp.text

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_container_mcp_service')
    def test_add_from_config_stream_emits_started_and_success(self, mock_add, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        container_info = {"container_id": "cid", "mcp_url": "http://localhost:8080/mcp"}
        result = {"mcp_id": 1, "container_id": "cid"}

        async def deploy(**kwargs):
            await kwargs["on_container_started"](container_info)
            return result

        mock_add.side_effect = deploy

        resp = client.post("/mcp/add-from-config/stream", json={
            "name": "svc", "source": "local", "port": 8080,
            "mcp_config": {"mcpServers": {"svc": {"command": "echo"}}},
        }, headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.OK
        assert '"status": "container_started"' in resp.text
        assert '"status": "success"' in resp.text

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_container_mcp_service')
    def test_add_from_config_stream_emits_tenant_limit_error(self, mock_add, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")

        async def reject(**_kwargs):
            raise TenantResourceLimitError(
                "MCP service tenant limit reached: maximum 1000 MCP services per tenant",
                resource="mcp_services",
                scope="tenant",
                limit=1000,
                current_count=1000,
            )

        mock_add.side_effect = reject
        resp = client.post("/mcp/add-from-config/stream", json={
            "name": "over-limit", "source": "local", "port": 8080,
            "mcp_config": {"mcpServers": {"svc": {"command": "echo"}}},
        }, headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.OK
        assert '"status": "error"' in resp.text
        assert '"code": "120104"' in resp.text
        assert '"limit": 1000' in resp.text

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.upload_and_start_mcp_image')
    def test_upload_image_stream_emits_started_and_success(self, mock_upload, mock_auth):
        mock_auth.return_value = ("uid", "auth-tenant", "en")
        container_info = {"container_id": "cid", "mcp_url": "http://localhost:8080/mcp"}

        async def upload(**kwargs):
            await kwargs["on_container_started"](container_info)
            return {"status": "success", "container_id": "cid"}

        mock_upload.side_effect = upload
        resp = client.post(
            "/mcp/upload-image/stream",
            files={"file": ("test.tar", b"tar-data", "application/x-tar")},
            data={"port": "8080", "service_name": "svc"},
            headers=AUTH_HEADER,
        )

        assert resp.status_code == HTTPStatus.OK
        assert '"status": "container_started"' in resp.text
        assert '"status": "success"' in resp.text

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.upload_and_start_mcp_image')
    def test_upload_image_stream_returns_generic_error(self, mock_upload, mock_auth):
        mock_auth.return_value = ("uid", "auth-tenant", "en")
        mock_upload.side_effect = RuntimeError("internal upload details")

        resp = client.post(
            "/mcp/upload-image/stream",
            files={"file": ("test.tar", b"tar-data", "application/x-tar")},
            data={"port": "8080", "service_name": "svc"},
            headers=AUTH_HEADER,
        )

        assert resp.status_code == HTTPStatus.OK
        assert "internal upload details" not in resp.text
        assert '"detail": "Failed to upload and start MCP container"' in resp.text

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.upload_and_start_mcp_image')
    def test_upload_image_stream_returns_name_conflict(self, mock_upload, mock_auth):
        mock_auth.return_value = ("uid", "auth-tenant", "en")
        mock_upload.side_effect = MCPNameIllegal("MCP service name already exists")

        resp = client.post(
            "/mcp/upload-image/stream",
            files={"file": ("test.tar", b"tar-data", "application/x-tar")},
            data={"port": "8080", "service_name": "svc"},
            headers=AUTH_HEADER,
        )

        assert resp.status_code == HTTPStatus.OK
        assert '"status": "error"' in resp.text
        assert '"detail": "MCP service name already exists"' in resp.text

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.upload_and_start_mcp_image')
    def test_upload_image_returns_archive_validation_error(self, mock_upload, mock_auth):
        mock_auth.return_value = ("uid", "auth-tenant", "en")
        mock_upload.side_effect = McpValidationError("The uploaded archive is not approved")
        upload_args = {
            "files": {"file": ("test.tar", b"tar-data", "application/x-tar")},
            "data": {"port": "8080", "service_name": "svc"},
            "headers": AUTH_HEADER,
        }

        streaming_response = client.post("/mcp/upload-image/stream", **upload_args)
        json_response = client.post("/mcp/upload-image", **upload_args)

        assert streaming_response.status_code == HTTPStatus.OK
        assert '"status": "error"' in streaming_response.text
        assert '"detail": "The uploaded archive is not approved"' in streaming_response.text
        assert json_response.status_code == HTTPStatus.BAD_REQUEST
        assert json_response.json()["detail"] == "The uploaded archive is not approved"


# ============================================================================
# PUT /mcp/update
# ============================================================================

class TestUpdateMcpService:
    """Test PUT /mcp/update"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.update_mcp_service')
    def test_update_success(self, mock_update, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        resp = client.put("/mcp/update", json={
            "mcp_id": 1, "name": "new-name", "server_url": "http://new.url",
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK

    @pytest.mark.parametrize("url_field", [{}, {"server_url": None}, {"server_url": ""}])
    @pytest.mark.parametrize("container_id", ["pod-uid", None])
    @patch('management.api.mcp.remote_mcp.get_current_user_info', return_value=("uid", "tid", "en"))
    @patch('management.services.mcp.service.update_mcp_record_manage_fields_by_id')
    @patch('management.services.mcp.service.require_mcp_edit')
    def test_update_with_blank_url(self, mock_edit, mock_update, mock_auth, url_field, container_id):
        existing_url = "http://mcp-echo:8080/mcp"
        mock_edit.return_value = {"mcp_name": "echo", "container_id": container_id, "mcp_server": existing_url}

        resp = client.put("/mcp/update", json={"mcp_id": 1, "name": "echo", **url_field}, headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.OK
        assert mock_update.call_args.kwargs["server_url"] == (
            existing_url if container_id else url_field.get("server_url")
        )

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.update_mcp_service')
    def test_update_not_found(self, mock_update, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_update.side_effect = McpNotFoundError("not found")
        resp = client.put("/mcp/update", json={
            "mcp_id": 999, "name": "x", "server_url": "http://u",
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.NOT_FOUND

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.update_mcp_service')
    def test_update_with_custom_headers(self, mock_update, mock_auth):
        """Test that custom_headers is passed to update_mcp_service (line 243)."""
        mock_auth.return_value = ("uid", "tid", "en")
        resp = client.put("/mcp/update", json={
            "mcp_id": 1, "name": "new-name", "server_url": "http://new.url",
            "custom_headers": {"X-Updated-Header": "new-value"},
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        mock_update.assert_called_once()
        call_kwargs = mock_update.call_args[1]
        assert call_kwargs["custom_headers"] == {"X-Updated-Header": "new-value"}

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.update_mcp_service')
    def test_update_clears_custom_headers(self, mock_update, mock_auth):
        """Test that empty custom_headers can be passed (line 243)."""
        mock_auth.return_value = ("uid", "tid", "en")
        resp = client.put("/mcp/update", json={
            "mcp_id": 1, "name": "new-name", "server_url": "http://new.url",
            "custom_headers": {},
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        call_kwargs = mock_update.call_args[1]
        assert call_kwargs["custom_headers"] == {}

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.update_mcp_service')
    def test_update_name_conflict(self, mock_update, mock_auth):
        """McpNameConflictError should return 409 CONFLICT."""
        mock_auth.return_value = ("uid", "tid", "en")
        mock_update.side_effect = McpNameConflictError("MCP name already exists")
        resp = client.put("/mcp/update", json={
            "mcp_id": 1, "name": "existing-name", "server_url": "http://url",
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.CONFLICT

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.update_mcp_service')
    def test_update_forwards_ssl_verify(self, mock_update, mock_auth):
        """ssl_verify is forwarded; omission keeps the stored value (None)."""
        mock_auth.return_value = ("uid", "tid", "en")
        resp = client.put("/mcp/update", json={
            "mcp_id": 1, "name": "new-name", "server_url": "http://new.url",
            "ssl_verify": False,
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert mock_update.call_args[1]["ssl_verify"] is False

        resp = client.put("/mcp/update", json={
            "mcp_id": 1, "name": "new-name", "server_url": "http://new.url",
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert mock_update.call_args[1]["ssl_verify"] is None


# ============================================================================
# DELETE /mcp/{mcp_id}
# ============================================================================

class TestDeleteMcpService:
    """Test DELETE /mcp/{mcp_id}"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.delete_mcp_service')
    def test_delete_success(self, mock_delete, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        resp = client.delete("/mcp/1", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.delete_mcp_service')
    def test_delete_not_found(self, mock_delete, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_delete.side_effect = McpNotFoundError("not found")
        resp = client.delete("/mcp/999", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.NOT_FOUND


# ============================================================================
# DELETE /mcp/container/{container_id}
# ============================================================================

class TestStopMcpContainer:
    """Test DELETE /mcp/container/{container_id}"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.delete_mcp_by_container_id')
    @patch('management.api.mcp.remote_mcp.MCPContainerManager')
    def test_stop_container_success(self, mock_mgr_cls, mock_delete, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_mgr = MagicMock()
        mock_mgr.stop_mcp_container = AsyncMock(return_value=True)
        mock_mgr_cls.return_value = mock_mgr

        resp = client.delete("/mcp/container/container-123", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.MCPContainerManager')
    def test_stop_container_not_found(self, mock_mgr_cls, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_mgr = MagicMock()
        mock_mgr.stop_mcp_container = AsyncMock(return_value=False)
        mock_mgr_cls.return_value = mock_mgr

        resp = client.delete("/mcp/container/nonexistent", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.NOT_FOUND

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.MCPContainerManager')
    def test_stop_container_docker_unavailable(self, mock_mgr_cls, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_mgr_cls.side_effect = MCPContainerError("Docker unavailable")

        resp = client.delete("/mcp/container/container-123", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.SERVICE_UNAVAILABLE


# ============================================================================
# GET /mcp/list
# ============================================================================

class TestGetMcpList:
    """Test GET /mcp/list"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.list_visible_mcp_records')
    def test_installation_status_only_uses_current_tenant_and_excludes_credentials(self, mock_records, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_records.return_value = ([
            {"market_id": 3, "enabled": False, "authorization_token": "fixture-secret"},
            {"market_id": None, "enabled": True},
        ], [])
        resp = client.get("/mcp/list?installation_status_only=true&tenant_id=other", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert resp.json()["remote_mcp_server_list"] == [{"market_id": 3, "enabled": False}]
        mock_records.assert_called_once_with("tid", "uid")

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.get_remote_mcp_server_list')
    def test_list_success(self, mock_list, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_list.return_value = [
            {"remote_mcp_server_name": "svc1", "remote_mcp_server": "http://srv1", "status": True},
        ]
        resp = client.get("/mcp/list", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert len(resp.json()["remote_mcp_server_list"]) == 1

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.get_remote_mcp_server_list')
    def test_list_with_tenant_id(self, mock_list, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_list.return_value = []
        resp = client.get("/mcp/list?tenant_id=explicit_tid", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    def test_list_unauthorized(self, mock_auth):
        mock_auth.side_effect = UnauthorizedError("unauthorized")
        resp = client.get("/mcp/list", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.UNAUTHORIZED


# ============================================================================
# POST /mcp/refresh-tools
# ============================================================================

class TestRefreshTools:
    """Test POST /mcp/refresh-tools"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch_grant_checks()
    @patch('management.api.mcp.remote_mcp.refresh_mcp_service_tool_count')
    def test_refresh_success(self, mock_refresh, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        resp = client.post("/mcp/refresh-tools?mcp_id=1", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert resp.json()["status"] == "success"

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch_grant_checks()
    @patch('management.api.mcp.remote_mcp.refresh_mcp_service_tool_count')
    def test_refresh_not_found(self, mock_refresh, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_refresh.side_effect = McpNotFoundError("not found")
        resp = client.post("/mcp/refresh-tools?mcp_id=999", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.NOT_FOUND

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch_grant_checks()
    @patch('management.api.mcp.remote_mcp.refresh_mcp_service_tool_count')
    def test_refresh_validation_error(self, mock_refresh, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_refresh.side_effect = McpValidationError("invalid")
        resp = client.post("/mcp/refresh-tools?mcp_id=1", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.BAD_REQUEST

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch_grant_checks()
    @patch('management.api.mcp.remote_mcp.refresh_mcp_service_tool_count')
    def test_refresh_connection_error(self, mock_refresh, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_refresh.side_effect = MCPConnectionError("connection failed")
        resp = client.post("/mcp/refresh-tools?mcp_id=1", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.SERVICE_UNAVAILABLE

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch_grant_checks()
    @patch('management.api.mcp.remote_mcp.refresh_mcp_service_tool_count')
    def test_refresh_server_error(self, mock_refresh, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_refresh.side_effect = RuntimeError("unexpected")
        resp = client.post("/mcp/refresh-tools?mcp_id=1", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.INTERNAL_SERVER_ERROR


# ============================================================================
# POST /mcp/test-connection
# ============================================================================

class TestMcpConnection:
    """Test POST /mcp/test-connection"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.test_mcp_connection')
    def test_connection_success(self, mock_test, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_test.return_value = True
        resp = client.post("/mcp/test-connection", json={
            "server_url": "http://example.com/mcp",
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert resp.json()["success"] is True

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.test_mcp_connection')
    def test_connection_failure(self, mock_test, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_test.return_value = False
        resp = client.post("/mcp/test-connection", json={
            "server_url": "http://example.com/mcp",
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert resp.json()["success"] is False

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.test_mcp_connection')
    def test_connection_exception(self, mock_test, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_test.side_effect = RuntimeError("connection timeout")
        resp = client.post("/mcp/test-connection", json={
            "server_url": "http://example.com/mcp",
        }, headers=AUTH_HEADER)
        # test-connection catches all exceptions and returns 200 with success=False
        assert resp.status_code == HTTPStatus.OK
        assert resp.json()["success"] is False
        assert "connection timeout" in resp.json()["error"]

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.test_mcp_connection')
    def test_connection_forwards_ssl_verify(self, mock_test, mock_auth):
        """ssl_verify is forwarded and defaults to enabled."""
        mock_auth.return_value = ("uid", "tid", "en")
        mock_test.return_value = True
        resp = client.post("/mcp/test-connection", json={
            "server_url": "http://example.com/mcp", "ssl_verify": False,
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert mock_test.call_args[1]["ssl_verify"] is False

        resp = client.post("/mcp/test-connection", json={
            "server_url": "http://example.com/mcp",
        }, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert mock_test.call_args[1]["ssl_verify"] is True


# ============================================================================
# GET /mcp/record/{mcp_id}
# ============================================================================

class TestGetMcpRecord:
    """Test GET /mcp/record/{mcp_id}"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.get_mcp_record_by_id')
    def test_get_record_success(self, mock_get, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_get.return_value = {"mcp_name": "svc", "mcp_server": "http://srv", "authorization_token": "tok"}
        resp = client.get("/mcp/record/1", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert resp.json()["mcp_name"] == "svc"

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.get_mcp_record_by_id')
    def test_get_record_with_custom_headers(self, mock_get, mock_auth):
        """Test that custom_headers is returned in response (line 426)."""
        mock_auth.return_value = ("uid", "tid", "en")
        mock_get.return_value = {
            "mcp_name": "svc",
            "mcp_server": "http://srv",
            "authorization_token": "tok",
            "custom_headers": {"X-Custom-Header": "test-value", "X-Api-Key": "secret"},
        }
        resp = client.get("/mcp/record/1", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        data = resp.json()
        assert data["custom_headers"] == {"X-Custom-Header": "test-value", "X-Api-Key": "secret"}
        assert data["mcp_name"] == "svc"
        assert data["authorization_token"] == "tok"

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.get_mcp_record_by_id')
    def test_get_record_with_empty_custom_headers(self, mock_get, mock_auth):
        """Test that empty custom_headers is returned correctly (line 426)."""
        mock_auth.return_value = ("uid", "tid", "en")
        mock_get.return_value = {
            "mcp_name": "svc",
            "mcp_server": "http://srv",
            "authorization_token": "tok",
            "custom_headers": {},
        }
        resp = client.get("/mcp/record/1", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert resp.json()["custom_headers"] == {}

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.get_mcp_record_by_id')
    def test_get_record_not_found(self, mock_get, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_get.return_value = None
        resp = client.get("/mcp/record/999", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.NOT_FOUND

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.get_mcp_record_by_id')
    def test_get_record_returns_ssl_verify(self, mock_get, mock_auth):
        """ssl_verify is returned in the record response for edit prefill."""
        mock_auth.return_value = ("uid", "tid", "en")
        mock_get.return_value = {
            "mcp_name": "svc",
            "mcp_server": "http://srv",
            "authorization_token": "tok",
            "custom_headers": None,
            "ssl_verify": False,
        }
        resp = client.get("/mcp/record/1", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert resp.json()["ssl_verify"] is False


# ============================================================================
# GET /mcp/healthcheck
# ============================================================================

class TestHealthcheck:
    """Test GET /mcp/healthcheck"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch_grant_checks()
    @patch('management.api.mcp.remote_mcp.check_mcp_service_health')
    def test_healthcheck_healthy(self, mock_check, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_check.return_value = "healthy"
        resp = client.get("/mcp/healthcheck?mcp_id=1", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert resp.json()["data"]["health_status"] == "healthy"

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch_grant_checks()
    @patch('management.api.mcp.remote_mcp.check_mcp_service_health')
    def test_healthcheck_not_found(self, mock_check, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_check.side_effect = McpNotFoundError("not found")
        resp = client.get("/mcp/healthcheck?mcp_id=999", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.NOT_FOUND

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch_grant_checks()
    @patch('management.api.mcp.remote_mcp.check_mcp_service_health')
    def test_healthcheck_connection_error(self, mock_check, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_check.side_effect = MCPConnectionError("unreachable")
        resp = client.get("/mcp/healthcheck?mcp_id=1", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.SERVICE_UNAVAILABLE


# ============================================================================
# GET /mcp/port/check
# ============================================================================

class TestPortCheck:
    """Test GET /mcp/port/check"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.check_container_port_conflict')
    def test_port_available(self, mock_check, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_check.return_value = True
        resp = client.get("/mcp/port/check?port=8080", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert resp.json()["data"]["available"] is True

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.check_container_port_conflict')
    def test_port_in_use(self, mock_check, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_check.return_value = False
        resp = client.get("/mcp/port/check?port=8080", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert resp.json()["data"]["available"] is False


# ============================================================================
# GET /mcp/port/suggest
# ============================================================================

class TestPortSuggest:
    """Test GET /mcp/port/suggest"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.suggest_container_port')
    def test_port_suggest(self, mock_suggest, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_suggest.return_value = 5000
        resp = client.get("/mcp/port/suggest", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert resp.json()["data"]["port"] == 5000


# ============================================================================
# POST /mcp/enable
# ============================================================================

class TestEnableMcpService:
    """Test POST /mcp/enable"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.update_mcp_service_enabled')
    def test_enable_success(self, mock_enable, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        resp = client.post("/mcp/enable", json={"mcp_id": 1}, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        mock_enable.assert_called_once_with(tenant_id="tid", user_id="uid", mcp_id=1, enabled=True)

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.update_mcp_service_enabled')
    def test_enable_not_found(self, mock_enable, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_enable.side_effect = McpNotFoundError("not found")
        resp = client.post("/mcp/enable", json={"mcp_id": 999}, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.NOT_FOUND

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.update_mcp_service_enabled')
    def test_enable_name_conflict(self, mock_enable, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_enable.side_effect = McpNameConflictError("name conflict")
        resp = client.post("/mcp/enable", json={"mcp_id": 1}, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.CONFLICT


# ============================================================================
# POST /mcp/disable
# ============================================================================

class TestDisableMcpService:
    """Test POST /mcp/disable"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.update_mcp_service_enabled')
    def test_disable_success(self, mock_enable, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        resp = client.post("/mcp/disable", json={"mcp_id": 1}, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        mock_enable.assert_called_once_with(tenant_id="tid", user_id="uid", mcp_id=1, enabled=False)

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.update_mcp_service_enabled')
    def test_disable_not_found(self, mock_enable, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_enable.side_effect = McpNotFoundError("not found")
        resp = client.post("/mcp/disable", json={"mcp_id": 999}, headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.NOT_FOUND


# ============================================================================
# GET /mcp/containers
# ============================================================================

class TestListContainers:
    """Test GET /mcp/containers"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.attach_mcp_container_permissions')
    @patch('management.api.mcp.remote_mcp.MCPContainerManager')
    def test_list_containers_success(self, mock_mgr_cls, mock_attach, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_mgr = MagicMock()
        mock_mgr.list_mcp_containers.return_value = [{"container_id": "c1"}]
        mock_mgr_cls.return_value = mock_mgr
        mock_attach.return_value = [{"container_id": "c1", "permission": "EDIT"}]

        resp = client.get("/mcp/containers", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        assert len(resp.json()["containers"]) == 1

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.MCPContainerManager')
    def test_list_containers_docker_unavailable(self, mock_mgr_cls, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_mgr_cls.side_effect = MCPContainerError("Docker unavailable")
        resp = client.get("/mcp/containers", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.SERVICE_UNAVAILABLE


# ============================================================================
# GET /mcp/container/{container_id}/logs
# ============================================================================

class TestGetContainerLogs:
    """Test GET /mcp/container/{container_id}/logs"""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.require_visible_container')
    @patch('management.api.mcp.remote_mcp.resource_read_tenant', return_value=None)
    @patch('management.api.mcp.remote_mcp.MCPContainerManager')
    def test_get_logs_success(self, mock_mgr_cls, mock_read, mock_visible, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_mgr = MagicMock()

        async def mock_stream(container_id, tail=100, follow=True):
            yield "line1"
            yield "line2"

        mock_mgr.stream_container_logs = mock_stream
        mock_mgr.list_mcp_containers.return_value = [{"container_id": "cid"}]
        mock_mgr_cls.return_value = mock_mgr

        resp = client.get("/mcp/container/cid/logs?follow=false", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.OK
        mock_mgr.list_mcp_containers.assert_called_once_with(tenant_id="tid")
        mock_visible.assert_called_once_with(tenant_id="tid", container_id="cid", user_id="uid")

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.MCPContainerManager')
    def test_get_logs_docker_unavailable(self, mock_mgr_cls, mock_auth):
        mock_auth.return_value = ("uid", "tid", "en")
        mock_mgr_cls.side_effect = MCPContainerError("Docker unavailable")
        resp = client.get("/mcp/container/cid/logs", headers=AUTH_HEADER)
        assert resp.status_code == HTTPStatus.SERVICE_UNAVAILABLE


# ============================================================================
# Grant checks of the record routes
# ============================================================================

class TestRecordRoutesRequireAGrant:
    """Tools, refresh-tools and healthcheck need a grant on the named service."""

    SERVICE_ROUTES = [
        ("get", "/mcp/tools?mcp_id=7", "list_mcp_service_tools_by_id"),
        ("post", "/mcp/refresh-tools?mcp_id=7", "refresh_mcp_service_tool_count"),
        ("get", "/mcp/healthcheck?mcp_id=7", "check_mcp_service_health"),
    ]

    @pytest.mark.parametrize("method,path,service", SERVICE_ROUTES)
    @ordinary_user()
    @without_grant()
    def test_a_service_without_a_grant_is_answered_as_not_found(self, mock_load, method, path, service):
        with patch.object(remote_app, service, new_callable=AsyncMock) as mock_service:
            resp = getattr(contract_client, method)(path, headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.NOT_FOUND
        assert resp.json() == {"message": "MCP record not found"}
        mock_load.assert_called_once_with(7, "tid", "uid")
        mock_service.assert_not_awaited()

    @pytest.mark.parametrize("method,path", [route[:2] for route in SERVICE_ROUTES[:2]])
    @inventory_reader()
    def test_an_inventory_reader_passes_without_a_grant_lookup(self, method, path):
        with patch('management.api.mcp.remote_mcp.load_visible_mcp_record') as mock_load, \
                patch('management.api.mcp.remote_mcp.list_mcp_service_tools_by_id', new_callable=AsyncMock,
                      return_value=[]), \
                patch('management.api.mcp.remote_mcp.refresh_mcp_service_tool_count', new_callable=AsyncMock):
            resp = getattr(contract_client, method)(path, headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.OK
        mock_load.assert_not_called()

    @inventory_reader()
    def test_an_inventory_reader_checks_health_without_writing_the_status(self):
        with patch('management.api.mcp.remote_mcp.load_visible_mcp_record') as mock_load, \
                patch('management.api.mcp.remote_mcp.check_mcp_service_health', new_callable=AsyncMock,
                      return_value="healthy") as mock_check:
            resp = contract_client.get("/mcp/healthcheck?mcp_id=7", headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.OK
        assert resp.json()["data"] == {"health_status": "healthy"}
        mock_load.assert_not_called()
        mock_check.assert_awaited_once_with(tenant_id="tid", user_id="uid", mcp_id=7, persist_status=False)

    @ordinary_user()
    @patch('management.api.mcp.remote_mcp.check_mcp_service_health', new_callable=AsyncMock, return_value="healthy")
    @patch('management.api.mcp.remote_mcp.load_visible_mcp_record', return_value=({"mcp_id": 7}, GrantAction.VIEW))
    def test_a_viewer_checks_health_and_keeps_the_status_write(self, mock_load, mock_check):
        resp = contract_client.get("/mcp/healthcheck?mcp_id=7", headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.OK
        mock_load.assert_called_once_with(7, "tid", "uid")
        mock_check.assert_awaited_once_with(tenant_id="tid", user_id="uid", mcp_id=7)

    @inventory_reader()
    @patch('management.api.mcp.remote_mcp.get_mcp_record_by_id', new_callable=AsyncMock, return_value=None)
    def test_the_record_route_stays_grant_based_for_an_inventory_reader(self, mock_record):
        resp = contract_client.get("/mcp/record/7", headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.NOT_FOUND
        assert resp.json() == {"message": "MCP record not found"}
        mock_record.assert_awaited_once_with(mcp_id=7, tenant_id="tid", user_id="uid")


# ============================================================================
# Grant checks of the container routes
# ============================================================================

class TestContainerLogsRequireAVisibleService:
    """The logs of a container follow the tenant of the request and the grant of the container's service."""

    def running_containers(self, *container_ids):
        manager = MagicMock()
        manager.list_mcp_containers.return_value = [{"container_id": cid} for cid in container_ids]

        async def stream(container_id, tail=100, follow=True):
            yield "line"

        manager.stream_container_logs = stream
        return patch('management.api.mcp.remote_mcp.MCPContainerManager', return_value=manager)

    @ordinary_user()
    @patch('management.api.mcp.remote_mcp.require_visible_container',
           side_effect=McpNotFoundError("MCP record not found"))
    def test_logs_answer_404_when_the_caller_cannot_see_the_service(self, mock_visible):
        with self.running_containers("cid"):
            resp = contract_client.get("/mcp/container/cid/logs?follow=false", headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.NOT_FOUND
        assert resp.json() == {"message": "MCP container not found"}
        mock_visible.assert_called_once_with(tenant_id="tid", container_id="cid", user_id="uid")

    @ordinary_user()
    def test_logs_are_read_after_the_visibility_check(self):
        with self.running_containers("cid"), \
                patch('management.api.mcp.remote_mcp.require_visible_container') as mock_visible:
            resp = contract_client.get("/mcp/container/cid/logs?follow=false", headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.OK
        assert "line" in resp.text
        mock_visible.assert_called_once_with(tenant_id="tid", container_id="cid", user_id="uid")

    @inventory_reader()
    def test_an_inventory_reader_passes_without_the_visibility_check(self):
        with self.running_containers("cid"), \
                patch('management.api.mcp.remote_mcp.require_visible_container') as mock_visible:
            resp = contract_client.get("/mcp/container/cid/logs?follow=false", headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.OK
        mock_visible.assert_not_called()

    @inventory_reader()
    def test_an_inventory_reader_gets_404_for_a_container_outside_the_tenant(self):
        with self.running_containers("other"):
            resp = contract_client.get("/mcp/container/cid/logs?follow=false", headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.NOT_FOUND
        assert resp.json() == {"message": "MCP container not found"}

    @ordinary_user()
    def test_a_caller_gets_404_for_a_container_the_tenant_does_not_hold(self):
        """The daemon serves every tenant, so a container of another tenant is not found for the caller."""
        with self.running_containers("other") as manager_class, \
                patch('management.api.mcp.remote_mcp.require_visible_container') as mock_visible:
            manager = manager_class.return_value
            manager.stream_container_logs = MagicMock()
            resp = contract_client.get("/mcp/container/cid/logs?follow=false", headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.NOT_FOUND
        assert resp.json() == {"message": "MCP container not found"}
        manager.list_mcp_containers.assert_called_once_with(tenant_id="tid")
        mock_visible.assert_not_called()
        manager.stream_container_logs.assert_not_called()


# ============================================================================
# Grant answers of the write routes
# ============================================================================

class TestWriteRoutesAnswerTheGrant:
    """Update, enable and disable distinguish a viewer from a caller without a grant."""

    WRITES = [
        ("put", "/mcp/update", {"mcp_id": 7, "name": "svc", "server_url": "http://srv/mcp"}),
        ("post", "/mcp/enable", {"mcp_id": 7}),
        ("post", "/mcp/disable", {"mcp_id": 7}),
    ]

    @staticmethod
    def not_found(*_args, **_kwargs):
        raise McpNotFoundError("MCP record not found")

    @staticmethod
    def viewer_only(*_args, **_kwargs):
        raise ForbiddenError("No permission to edit this MCP service")

    def call(self, method, path, body, refusal):
        with ordinary_user(), patch.multiple(
            remote_app, update_mcp_service=refusal, update_mcp_service_enabled=AsyncMock(side_effect=refusal),
        ):
            return getattr(contract_client, method)(path, json=body, headers=AUTH_HEADER)

    @pytest.mark.parametrize("method,path,body", WRITES)
    def test_a_viewer_is_refused_with_403(self, method, path, body):
        resp = self.call(method, path, body, self.viewer_only)

        assert resp.status_code == HTTPStatus.FORBIDDEN
        assert resp.json() == {"message": "No permission to edit this MCP service"}

    @pytest.mark.parametrize("method,path,body", WRITES)
    def test_a_service_without_a_grant_is_not_found(self, method, path, body):
        resp = self.call(method, path, body, self.not_found)

        assert resp.status_code == HTTPStatus.NOT_FOUND
        assert resp.json() == {"message": "MCP record not found"}


# ============================================================================
# Grant field of the create and update requests
# ============================================================================

ADD_BODY = {"name": "svc", "server_url": "http://srv/mcp"}
CONFIG_BODY = {"name": "svc", "port": 8080, "mcp_config": {"mcpServers": {"svc": {"command": "echo", "args": []}}}}
UPDATE_BODY = {"mcp_id": 7, "name": "svc", "server_url": "http://srv/mcp"}
EVERYONE_GRANT = {"scope": "all", "items": []}


class TestGrantFieldOfCreateAndUpdate:
    """``grant`` reaches the services validated; the everyone scope and an unknown group are refused."""

    GRANT_ROUTES = [
        ("post", "/mcp/add", "add_mcp_service", ADD_BODY),
        ("post", "/mcp/add-from-config", "add_container_mcp_service", CONFIG_BODY),
        ("put", "/mcp/update", "update_mcp_service", UPDATE_BODY),
    ]

    def services(self, **behaviour):
        """Stub the three write services; a keyword sets the side effect of one of them."""
        self.stubs = {
            "add_mcp_service": AsyncMock(return_value=42),
            "add_container_mcp_service": AsyncMock(return_value={}),
            "update_mcp_service": MagicMock(),
        }
        for name, effect in behaviour.items():
            self.stubs[name].side_effect = effect
        return patch.multiple(remote_app, **self.stubs)

    @pytest.mark.parametrize("method,path,service,body", GRANT_ROUTES)
    def test_the_grant_is_passed_to_the_service_as_sent(self, method, path, service, body):
        with ordinary_user(), self.services():
            resp = getattr(contract_client, method)(
                path, json={**body, "grant": GROUP_GRANT}, headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.OK
        assert self.stubs[service].call_args.kwargs["grant"].model_dump() == GROUP_GRANT

    @pytest.mark.parametrize("method,path,service,body", GRANT_ROUTES)
    def test_a_grant_that_names_an_unknown_group_answers_400(self, method, path, service, body):
        rejected = ValidationError("Grant groups must be active and belong to the resource tenant")
        with ordinary_user(), self.services(**{service: rejected}):
            resp = getattr(contract_client, method)(
                path, json={**body, "grant": GROUP_GRANT}, headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.BAD_REQUEST
        assert resp.json() == {"message": {"code": "VALIDATION_ERROR"}}

    @pytest.mark.parametrize("method,path,service,body", GRANT_ROUTES)
    def test_the_everyone_scope_is_refused_before_any_service_runs(self, method, path, service, body):
        with ordinary_user(), self.services():
            resp = getattr(contract_client, method)(
                path, json={**body, "grant": EVERYONE_GRANT}, headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        for stub in self.stubs.values():
            stub.assert_not_called()

    def test_a_grant_that_names_one_group_twice_is_refused(self):
        items = [{"group_id": 7, "action": "view"}, {"group_id": 7, "action": "edit"}]

        with ordinary_user(), self.services():
            resp = contract_client.post(
                "/mcp/add", json={**ADD_BODY, "grant": {"scope": "groups", "items": items}}, headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        self.stubs["add_mcp_service"].assert_not_called()

    def test_the_legacy_fields_are_still_forwarded(self):
        with ordinary_user(), self.services():
            resp = contract_client.post(
                "/mcp/add", json={**ADD_BODY, "group_ids": "8", "ingroup_permission": "EDIT"}, headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.OK
        kwargs = self.stubs["add_mcp_service"].call_args.kwargs
        assert (kwargs["group_ids"], kwargs["ingroup_permission"], kwargs["grant"]) == ("8", "EDIT", None)

    def test_the_stream_route_passes_the_grant_to_the_deployment(self):
        async def deploy(**kwargs):
            await kwargs["on_container_started"]({"container_id": "cid"})
            return {"mcp_id": 1}

        with ordinary_user(), patch(
            'management.api.mcp.remote_mcp.add_container_mcp_service', new_callable=AsyncMock, side_effect=deploy,
        ) as mock_add:
            resp = contract_client.post(
                "/mcp/add-from-config/stream", json={**CONFIG_BODY, "grant": GROUP_GRANT}, headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.OK
        assert '"status": "success"' in resp.text
        assert mock_add.call_args.kwargs["grant"].model_dump() == GROUP_GRANT

    def test_the_stream_route_refuses_the_everyone_scope(self):
        with ordinary_user(), patch(
            'management.api.mcp.remote_mcp.add_container_mcp_service', new_callable=AsyncMock,
        ) as mock_add:
            resp = contract_client.post(
                "/mcp/add-from-config/stream", json={**CONFIG_BODY, "grant": EVERYONE_GRANT}, headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        mock_add.assert_not_awaited()

    def test_the_upload_form_passes_its_grant_as_a_validated_request(self):
        with ordinary_user(), patch(
            'management.api.mcp.remote_mcp.upload_and_start_mcp_image', new_callable=AsyncMock, return_value={},
        ) as mock_upload:
            resp = contract_client.post(
                "/mcp/upload-image",
                files={"file": ("image.tar", b"tar", "application/x-tar")},
                data={"port": "8080", "grant": json.dumps(GROUP_GRANT)},
                headers=AUTH_HEADER,
            )

        assert resp.status_code == HTTPStatus.OK
        assert mock_upload.call_args.kwargs["grant"].model_dump() == GROUP_GRANT

    @pytest.mark.parametrize("grant", [json.dumps(EVERYONE_GRANT), "{not json"])
    def test_the_upload_form_refuses_a_grant_that_does_not_validate(self, grant):
        with ordinary_user(), patch(
            'management.api.mcp.remote_mcp.upload_and_start_mcp_image', new_callable=AsyncMock,
        ) as mock_upload:
            resp = contract_client.post(
                "/mcp/upload-image",
                files={"file": ("image.tar", b"tar", "application/x-tar")},
                data={"port": "8080", "grant": grant},
                headers=AUTH_HEADER,
            )

        assert resp.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        mock_upload.assert_not_awaited()

    def test_the_upload_form_answers_400_for_an_unknown_group(self):
        rejected = ValidationError("Grant groups must be active and belong to the resource tenant")
        with ordinary_user(), patch(
            'management.api.mcp.remote_mcp.upload_and_start_mcp_image', new_callable=AsyncMock, side_effect=rejected,
        ):
            resp = contract_client.post(
                "/mcp/upload-image",
                files={"file": ("image.tar", b"tar", "application/x-tar")},
                data={"port": "8080", "grant": json.dumps(GROUP_GRANT)},
                headers=AUTH_HEADER,
            )

        assert resp.status_code == HTTPStatus.BAD_REQUEST
        assert resp.json() == {"message": {"code": "VALIDATION_ERROR"}}


# ============================================================================
# Inventory read of the list route
# ============================================================================

class TestListInventoryRead:
    """An inventory reader lists every service read-only; an ordinary user lists the granted ones."""

    def test_an_inventory_reader_lists_every_service_without_configuration_details(self):
        record = {"mcp_id": 1, "registry_json": {"image": "i"}, "config_json": {"k": "v"}, "shared_fields": {"a": True}}
        with inventory_reader(), patch(
            'management.api.mcp.remote_mcp.get_remote_mcp_server_list', new_callable=AsyncMock, return_value=[dict(record)],
        ) as mock_list:
            resp = contract_client.get("/mcp/list", headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.OK
        mock_list.assert_awaited_once_with(tenant_id="tid", is_need_auth=False, include_author=True)
        item = resp.json()["remote_mcp_server_list"][0]
        assert (item["permission"], item["registry_json"], item["config_json"], item["shared_fields"]) == (
            "READ_ONLY", None, None, None,
        )

    def test_an_ordinary_user_gets_the_granted_services_with_credentials(self):
        with ordinary_user(), patch(
            'management.api.mcp.remote_mcp.get_remote_mcp_server_list', new_callable=AsyncMock,
            return_value=[{"mcp_id": 1, "authorization_token": "tok", "permission": "EDIT"}],
        ) as mock_list:
            resp = contract_client.get("/mcp/list", headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.OK
        mock_list.assert_awaited_once_with(tenant_id="tid", user_id="uid", is_need_auth=True, include_author=True)
        assert resp.json()["remote_mcp_server_list"] == [{"mcp_id": 1, "authorization_token": "tok", "permission": "EDIT"}]


# ============================================================================
# Security audit entries
# ============================================================================

class TestMcpAuditEntries:
    """Security audit entries emitted by MCP service management endpoints."""

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.add_mcp_service', new_callable=AsyncMock)
    def test_add_emits_audit_entry_without_credentials(self, mock_add, mock_auth, caplog):
        """Successful add records name/source/server_url, never credentials."""
        import logging
        mock_auth.return_value = ("uid", "tid", "en")
        mock_add.return_value = 42

        with caplog.at_level(logging.INFO, logger="audit.security"):
            resp = client.post("/mcp/add", headers=AUTH_HEADER, json={
                "name": "external-mcp",
                "server_url": "https://external.example.com/sse",
                "authorization_token": "sk-secret-token",
                "custom_headers": {"X-Api-Key": "header-secret"},
            })

        assert resp.status_code == HTTPStatus.OK
        messages = [record.getMessage() for record in caplog.records
                    if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=mcp_add" in messages[0]
        assert "result=success" in messages[0]
        assert "user_id=uid" in messages[0]
        assert '"name":"external-mcp"' in messages[0]
        assert '"server_url":"https://external.example.com/sse"' in messages[0]
        assert "sk-secret-token" not in messages[0]
        assert "header-secret" not in messages[0]

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.delete_mcp_service', new_callable=AsyncMock)
    def test_delete_emits_audit_entry(self, mock_delete, mock_auth, caplog):
        """Successful delete records the removed mcp_id."""
        import logging
        mock_auth.return_value = ("uid", "tid", "en")

        with caplog.at_level(logging.INFO, logger="audit.security"):
            resp = client.delete("/mcp/9", headers=AUTH_HEADER)

        assert resp.status_code == HTTPStatus.OK
        messages = [record.getMessage() for record in caplog.records
                    if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=mcp_delete" in messages[0]
        assert "user_id=uid" in messages[0]
        assert '"mcp_id":9' in messages[0]

    @patch('management.api.mcp.remote_mcp.get_current_user_info')
    @patch('management.api.mcp.remote_mcp.update_mcp_service_enabled', new_callable=AsyncMock)
    def test_disable_emits_audit_entry(self, mock_update, mock_auth, caplog):
        """Successful disable records the toggled mcp_id."""
        import logging
        mock_auth.return_value = ("uid", "tid", "en")

        with caplog.at_level(logging.INFO, logger="audit.security"):
            resp = client.post("/mcp/disable", headers=AUTH_HEADER, json={"mcp_id": 4})

        assert resp.status_code == HTTPStatus.OK
        messages = [record.getMessage() for record in caplog.records
                    if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=mcp_disable" in messages[0]
        assert '"mcp_id":4' in messages[0]


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])


@pytest.fixture(autouse=True)
def isolate_latest_review_projection(monkeypatch):
    """Keep API unit tests isolated from the new application-summary database query."""
    module = types.ModuleType("management.services.repository.reviews")
    module.attach_latest_reviews = MagicMock()
    monkeypatch.setitem(sys.modules, "management.services.repository.reviews", module)
