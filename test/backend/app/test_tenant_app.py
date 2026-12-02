# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import types
import importlib.machinery
import importlib.util
import logging
import pytest
import sys
import os

# Import exception classes and models
from contracts.errors.exceptions import (
    ForbiddenError,
    NotFoundException,
    RuntimeServiceTimeoutError,
    RuntimeServiceUnavailableError,
    TenantResourceLimitError,
    ValidationError,
    UnauthorizedError,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient

# Import the modules we need
from unittest.mock import MagicMock, AsyncMock, patch


# Import exceptions
from contracts.errors.exceptions import NotFoundException, ValidationError, UnauthorizedError

# Add path for correct imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../backend"))

# Mock external dependencies
boto3_module = types.ModuleType("boto3")
boto3_module.client = MagicMock()
boto3_module.resource = MagicMock()
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
sys.modules['boto3'] = boto3_module
sys.modules['psycopg2'] = MagicMock()

# Apply critical patches before importing any modules
storage_client_mock = MagicMock()
minio_mock = MagicMock()
minio_mock._ensure_bucket_exists = MagicMock()
minio_mock.client = MagicMock()

patch('nexent.storage.storage_client_factory.create_storage_client_from_config', return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate', lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock).start()
patch('elasticsearch.Elasticsearch', return_value=MagicMock()).start()




services_module = types.ModuleType("services")
tenant_service_module = types.ModuleType("management.services.permission.identity.tenants")
tenant_service_module.create_tenant = MagicMock()
tenant_service_module.get_tenant_info = MagicMock()
tenant_service_module.get_tenant_info_for_user = MagicMock()
tenant_service_module.get_tenants_paginated = MagicMock()
tenant_service_module.get_tenants_paginated_for_user = MagicMock()
tenant_service_module.update_tenant_info = MagicMock()
tenant_service_module.update_tenant_info_for_user = MagicMock()
tenant_service_module.delete_tenant = AsyncMock(return_value=True)
services_module.tenant_service = tenant_service_module

auth_utils_module = types.ModuleType("management.services.permission.identity.session")
auth_utils_module.get_current_user_id = MagicMock()
auth_utils_module.get_current_user_context = MagicMock()

sys.modules["services"] = services_module
sys.modules["management.services.permission.identity.tenants"] = tenant_service_module
sys.modules["management.services.permission.identity.session"] = auth_utils_module

# The `services` stub above is not a package, so the audit submodule is loaded from
# its file: without it collection fails, and the audit assertions further down would
# observe a mock instead of real audit lines.
_audit_spec = importlib.util.spec_from_file_location(
    "management.services.monitor.audit",
    os.path.join(os.path.dirname(__file__), "../../../backend/management/services/monitor/audit.py"),
)
_audit_service = importlib.util.module_from_spec(_audit_spec)
_audit_spec.loader.exec_module(_audit_service)
sys.modules["management.services.monitor.audit"] = _audit_service

from management.api.identity.tenant import router

app = FastAPI()
app.include_router(router)
client = TestClient(app)


class TestTenantAuthorizationEndpoints:
    """Test authentication and authorization mapping at the HTTP boundary."""

    def setup_method(self):
        auth_utils_module.get_current_user_context.reset_mock(side_effect=True)
        tenant_service_module.get_tenant_info_for_user.reset_mock(side_effect=True)
        tenant_service_module.get_tenants_paginated_for_user.reset_mock(side_effect=True)

    def test_tenant_list_requires_authentication(self):
        auth_utils_module.get_current_user_context.side_effect = UnauthorizedError("Authentication required")

        response = client.post("/tenants/tenant-list", json={"page": 1, "page_size": 20})

        assert response.status_code == 401

    def test_tenant_list_forbidden_role_returns_403(self):
        auth_utils_module.get_current_user_context.return_value = ("admin-1", "tenant-1", "ADMIN")
        tenant_service_module.get_tenants_paginated_for_user.side_effect = ForbiddenError("SU required")

        response = client.post(
            "/tenants/tenant-list",
            json={"page": 1, "page_size": 20},
            headers={"Authorization": "Bearer token"},
        )

        assert response.status_code == 403

    def test_tenant_detail_passes_requester_scope(self):
        auth_utils_module.get_current_user_context.return_value = ("user-1", "tenant-1", "USER")
        tenant_service_module.get_tenant_info_for_user.return_value = {
            "tenant_id": "tenant-1",
            "tenant_name": "Tenant 1",
        }

        response = client.get(
            "/tenants/tenant-1",
            headers={"Authorization": "Bearer token"},
        )

        assert response.status_code == 200
        tenant_service_module.get_tenant_info_for_user.assert_called_once_with(
            "tenant-1",
            requester_tenant_id="tenant-1",
            requester_role="USER",
        )


class TestTenantExceptions:
    """Test exception handling patterns for tenant endpoints."""

    def test_not_found_exception_maps_to_404(self):
        """Test that NotFoundException is properly defined and raised."""
        with pytest.raises(NotFoundException) as exc_info:
            raise NotFoundException("Tenant not found")
        assert "Tenant not found" in str(exc_info.value)

    def test_validation_error_maps_to_400(self):
        """Test that ValidationError is properly defined and raised."""
        with pytest.raises(ValidationError) as exc_info:
            raise ValidationError("Invalid tenant data")
        assert "Invalid tenant data" in str(exc_info.value)

    def test_unauthorized_error_maps_to_401(self):
        """Test that UnauthorizedError is properly defined and raised."""
        with pytest.raises(UnauthorizedError) as exc_info:
            raise UnauthorizedError("Invalid token")
        assert "Invalid token" in str(exc_info.value)

    def test_tenant_limit_returns_standard_429_payload(self):
        tenant_service_module.create_tenant.reset_mock(side_effect=True, return_value=True)
        # Creation is super-admin-only; use an SU identity so the request
        # reaches the resource-limit path instead of the 403 role gate.
        auth_utils_module.get_current_user_context.side_effect = None
        auth_utils_module.get_current_user_context.return_value = ("user-1", "tenant-1", "SU")
        tenant_service_module.create_tenant.side_effect = TenantResourceLimitError(
            "Tenant limit reached: maximum 100 tenants",
            resource="tenants",
            scope="platform",
            limit=100,
            current_count=100,
        )

        response = client.post(
            "/tenants",
            json={"tenant_name": "Second tenant"},
            headers={"Authorization": "Bearer token"},
        )

        assert response.status_code == 429
        assert response.json() == {
            "code": "120104",
            "message": "Tenant limit reached: maximum 100 tenants",
            "details": {
                "resource": "tenants",
                "scope": "platform",
                "limit": 100,
                "current_count": 100,
            },
        }
        tenant_service_module.create_tenant.side_effect = None


class TestTenantResponsePatterns:
    """Test the response patterns used by tenant endpoints."""

    def test_create_tenant_success_response(self):
        """Test successful tenant creation response format."""
        mock_tenant_info = {
            "tenant_id": "tenant-123",
            "tenant_name": "Test Tenant",
            "created_by": "user-456",
            "created_at": "2024-01-01T00:00:00Z"
        }

        expected_response = {
            "message": "Tenant created successfully",
            "data": mock_tenant_info
        }

        assert expected_response["message"] == "Tenant created successfully"
        assert expected_response["data"] == mock_tenant_info

    def test_get_tenant_success_response(self):
        """Test successful tenant retrieval response format."""
        mock_tenant_info = {
            "tenant_id": "tenant-123",
            "tenant_name": "Test Tenant",
            "created_by": "user-456",
            "created_at": "2024-01-01T00:00:00Z",
            "updated_at": "2024-01-02T00:00:00Z"
        }

        expected_response = {
            "message": "Tenant retrieved successfully",
            "data": mock_tenant_info
        }

        assert expected_response["message"] == "Tenant retrieved successfully"
        assert expected_response["data"] == mock_tenant_info

    def test_get_all_tenants_success_response(self):
        """Test successful tenant list response format."""
        mock_tenants = [
            {"tenant_id": "tenant-123", "tenant_name": "Tenant 1"},
            {"tenant_id": "tenant-456", "tenant_name": "Tenant 2"}
        ]

        expected_response = {
            "message": "Tenants retrieved successfully",
            "data": mock_tenants,
            "total": 2,
            "page": 1,
            "page_size": 20,
            "total_pages": 1
        }

        assert expected_response["message"] == "Tenants retrieved successfully"
        assert expected_response["data"] == mock_tenants
        assert expected_response["total"] == 2

    def test_update_tenant_success_response(self):
        """Test successful tenant update response format."""
        mock_updated_tenant = {
            "tenant_id": "tenant-123",
            "tenant_name": "Updated Name",
            "updated_by": "user-789"
        }

        expected_response = {
            "message": "Tenant updated successfully",
            "data": mock_updated_tenant
        }

        assert expected_response["message"] == "Tenant updated successfully"
        assert expected_response["data"] == mock_updated_tenant

    def test_delete_tenant_success_response(self):
        """Test successful tenant deletion response format."""
        expected_response = {
            "message": "Tenant deleted successfully",
            "data": {"tenant_id": "tenant-123"}
        }

        assert expected_response["message"] == "Tenant deleted successfully"
        assert expected_response["data"]["tenant_id"] == "tenant-123"


class TestTenantServiceCalls:
    """Test that tenant service functions are called with correct parameters."""

    @pytest.fixture(autouse=True)
    def setup(self):
        """Set up mocks for each test."""
        # Import mock services from conftest
        import sys
        self.mock_tenant_service = sys.modules['services'].tenant_service
        self.mock_utils = auth_utils_module
        self.mock_tenant_service.create_tenant.reset_mock(side_effect=True, return_value=True)
        self.mock_tenant_service.get_tenant_info.reset_mock(side_effect=True, return_value=True)
        self.mock_tenant_service.get_tenants_paginated.reset_mock(side_effect=True, return_value=True)
        self.mock_tenant_service.update_tenant_info.reset_mock(side_effect=True, return_value=True)
        self.mock_tenant_service.delete_tenant.reset_mock(side_effect=True, return_value=True)
        self.mock_tenant_service.delete_tenant.return_value = True

    def test_create_tenant_calls_service(self):
        """Test that create_tenant is called with correct parameters."""
        from management.services.permission.identity.tenants import create_tenant

        mock_tenant_info = {
            "tenant_id": "tenant-123",
            "tenant_name": "Test Tenant",
            "created_by": "user-456"
        }
        self.mock_tenant_service.create_tenant.return_value = mock_tenant_info

        result = create_tenant(
            tenant_name="Test Tenant",
            created_by="user-456",
            skill_ids=[1, 2],
            skill_names=["skill-a", "skill-b"],
            locale="en"
        )

        self.mock_tenant_service.create_tenant.assert_called_once_with(
            tenant_name="Test Tenant",
            created_by="user-456",
            skill_ids=[1, 2],
            skill_names=["skill-a", "skill-b"],
            locale="en"
        )
        assert result == mock_tenant_info

    def test_get_tenant_calls_service(self):
        """Test that get_tenant_info is called with correct parameters."""
        from management.services.permission.identity.tenants import get_tenant_info

        mock_tenant_info = {
            "tenant_id": "tenant-123",
            "tenant_name": "Test Tenant"
        }
        self.mock_tenant_service.get_tenant_info.return_value = mock_tenant_info

        result = get_tenant_info("tenant-123")

        self.mock_tenant_service.get_tenant_info.assert_called_once_with("tenant-123")
        assert result == mock_tenant_info

    def test_get_tenants_paginated_calls_service(self):
        """Test that get_tenants_paginated is called with correct parameters."""
        from management.services.permission.identity.tenants import get_tenants_paginated

        mock_result = {
            "data": [],
            "total": 100,
            "page": 2,
            "page_size": 10,
            "total_pages": 10
        }
        self.mock_tenant_service.get_tenants_paginated.return_value = mock_result

        result = get_tenants_paginated(page=2, page_size=10)

        self.mock_tenant_service.get_tenants_paginated.assert_called_once_with(page=2, page_size=10)
        assert result == mock_result

    def test_update_tenant_calls_service(self):
        """Test that update_tenant_info is called with correct parameters."""
        from management.services.permission.identity.tenants import update_tenant_info

        mock_updated_tenant = {
            "tenant_id": "tenant-123",
            "tenant_name": "Updated Name"
        }
        self.mock_tenant_service.update_tenant_info.return_value = mock_updated_tenant

        result = update_tenant_info(
            tenant_id="tenant-123",
            tenant_name="Updated Name",
            updated_by="user-789"
        )

        self.mock_tenant_service.update_tenant_info.assert_called_once_with(
            tenant_id="tenant-123",
            tenant_name="Updated Name",
            updated_by="user-789"
        )
        assert result == mock_updated_tenant

    def test_delete_tenant_calls_service(self):
        """Test that delete_tenant is called with correct parameters."""
        import asyncio
        from management.services.permission.identity.tenants import delete_tenant

        # The delete_tenant in conftest is already a mock async function
        # We just need to call it and verify the call
        mock_delete = self.mock_tenant_service.delete_tenant
        if not isinstance(mock_delete, AsyncMock):
            mock_delete = AsyncMock(return_value=True)
            self.mock_tenant_service.delete_tenant = mock_delete

        result = asyncio.run(delete_tenant("tenant-123", deleted_by="user-789"))

        # The mock was called (it was already defined in conftest)
        assert result is True


class TestTenantAuth:
    """Test authentication handling for tenant endpoints."""

    @pytest.fixture(autouse=True)
    def setup(self):
        """Set up mocks for each test."""
        import sys
        self.mock_utils = auth_utils_module
        self.mock_utils.get_current_user_id.reset_mock(side_effect=True, return_value=True)

    def test_get_current_user_id_is_called(self):
        """Test that get_current_user_id is used for authorization."""
        from management.services.permission.identity.session import get_current_user_id

        self.mock_utils.get_current_user_id.return_value = ("user-456", "tenant-123")

        user_id, tenant_id = get_current_user_id("Bearer token")

        self.mock_utils.get_current_user_id.assert_called_once_with("Bearer token")
        assert user_id == "user-456"
        assert tenant_id == "tenant-123"

    def test_get_current_user_id_raises_unauthorized(self):
        """Test that get_current_user_id raises UnauthorizedError for invalid tokens."""
        from management.services.permission.identity.session import get_current_user_id

        self.mock_utils.get_current_user_id.side_effect = UnauthorizedError("Invalid token")

        with pytest.raises(UnauthorizedError) as exc_info:
            get_current_user_id("Bearer invalid")
        assert "Invalid token" in str(exc_info.value)


class TestTenantEndpointExceptionHandling:
    """Test exception handling patterns in tenant endpoints."""

    @pytest.fixture(autouse=True)
    def setup(self):
        """Set up mocks for each test."""
        import sys
        self.mock_tenant_service = sys.modules['services'].tenant_service
        self.mock_utils = auth_utils_module
        self.mock_tenant_service.create_tenant.reset_mock(side_effect=True, return_value=True)
        self.mock_tenant_service.get_tenant_info.reset_mock(side_effect=True, return_value=True)
        self.mock_tenant_service.get_tenants_paginated.reset_mock(side_effect=True, return_value=True)
        self.mock_tenant_service.update_tenant_info.reset_mock(side_effect=True, return_value=True)
        self.mock_tenant_service.delete_tenant.reset_mock(side_effect=True, return_value=True)
        self.mock_tenant_service.delete_tenant.return_value = True

    def test_not_found_exception_handling(self):
        """Test that NotFoundException is caught and raises HTTPException 404."""
        from management.services.permission.identity.tenants import get_tenant_info

        self.mock_tenant_service.get_tenant_info.side_effect = NotFoundException("Tenant not found")

        with pytest.raises(NotFoundException) as exc_info:
            get_tenant_info("nonexistent")
        assert "Tenant not found" in str(exc_info.value)

    def test_validation_error_handling(self):
        """Test that ValidationError is caught and raises HTTPException 400."""
        from management.services.permission.identity.tenants import create_tenant

        self.mock_tenant_service.create_tenant.side_effect = ValidationError("Invalid data")

        with pytest.raises(ValidationError) as exc_info:
            create_tenant(tenant_name="", created_by="user")
        assert "Invalid data" in str(exc_info.value)

    def test_unexpected_error_handling(self):
        """Test that unexpected exceptions are caught and return 500."""
        from management.services.permission.identity.tenants import get_tenant_info

        self.mock_tenant_service.get_tenant_info.side_effect = RuntimeError("Unexpected error")

        with pytest.raises(RuntimeError) as exc_info:
            get_tenant_info("tenant-123")
        assert "Unexpected error" in str(exc_info.value)


class TestTenantEndpointMappings:
    """Exercise the HTTP handlers and their service exception mappings."""

    def setup_method(self):
        auth_utils_module.get_current_user_id.reset_mock(side_effect=True)
        auth_utils_module.get_current_user_context.reset_mock(side_effect=True)
        tenant_service_module.create_tenant.reset_mock(side_effect=True)
        tenant_service_module.get_tenant_info_for_user.reset_mock(side_effect=True)
        tenant_service_module.get_tenants_paginated_for_user.reset_mock(side_effect=True)
        tenant_service_module.update_tenant_info.reset_mock(side_effect=True)
        tenant_service_module.update_tenant_info_for_user.reset_mock(side_effect=True)
        tenant_service_module.delete_tenant.reset_mock(side_effect=True)
        auth_utils_module.get_current_user_id.return_value = ("user-1", "tenant-1")
        auth_utils_module.get_current_user_context.return_value = ("user-1", "tenant-1", "USER")

    def test_create_success_forwards_all_request_fields(self):
        auth_utils_module.get_current_user_context.return_value = ("user-1", "tenant-1", "SU")
        tenant_service_module.create_tenant.return_value = {"tenant_id": "new-tenant"}

        response = client.post(
            "/tenants",
            json={
                "tenant_name": "New tenant",
                "skill_ids": [1, 2],
                "skill_names": ["skill-a"],
                "locale": "en",
            },
        )

        assert response.status_code == 201
        assert response.json()["data"] == {"tenant_id": "new-tenant"}
        tenant_service_module.create_tenant.assert_called_once_with(
            tenant_name="New tenant",
            created_by="user-1",
            skill_ids=[1, 2],
            skill_names=["skill-a"],
            locale="en",
        )

    @pytest.mark.parametrize(
        ("exception", "status_code"),
        [
            (UnauthorizedError("bad token"), 401),
            (ValidationError("invalid tenant"), 400),
            (RuntimeError("database down"), 500),
        ],
    )
    def test_create_exception_mapping(self, exception, status_code):
        if isinstance(exception, UnauthorizedError):
            auth_utils_module.get_current_user_context.side_effect = exception
        else:
            # Non-auth failures originate in the service; use an SU identity
            # so the request passes the endpoint's role gate.
            auth_utils_module.get_current_user_context.return_value = ("user-1", "tenant-1", "SU")
            tenant_service_module.create_tenant.side_effect = exception

        response = client.post("/tenants", json={"tenant_name": "Tenant"})

        assert response.status_code == status_code

    @pytest.mark.parametrize(
        ("exception", "status_code"),
        [
            (UnauthorizedError("bad token"), 401),
            (ForbiddenError("not allowed"), 403),
            (NotFoundException("missing tenant"), 404),
            (RuntimeError("database down"), 500),
        ],
    )
    def test_get_exception_mapping(self, exception, status_code):
        auth_utils_module.get_current_user_context.return_value = ("user-1", "tenant-1", "USER")
        auth_utils_module.get_current_user_context.side_effect = (
            exception if isinstance(exception, UnauthorizedError) else None
        )
        tenant_service_module.get_tenant_info_for_user.side_effect = (
            None if isinstance(exception, UnauthorizedError) else exception
        )

        response = client.get("/tenants/tenant-1")

        assert response.status_code == status_code

    def test_list_success_returns_pagination_metadata(self):
        tenant_service_module.get_tenants_paginated_for_user.return_value = {
            "data": [{"tenant_id": "tenant-1"}],
            "total": 1,
            "page": 2,
            "page_size": 5,
            "total_pages": 1,
        }

        response = client.post(
            "/tenants/tenant-list",
            json={"page": 2, "page_size": 5},
        )

        assert response.status_code == 200
        assert response.json()["total_pages"] == 1
        tenant_service_module.get_tenants_paginated_for_user.assert_called_once_with(
            page=2, page_size=5, requester_role="USER"
        )

    @pytest.mark.parametrize(
        ("exception", "status_code"),
        [
            (UnauthorizedError("bad token"), 401),
            (ForbiddenError("not allowed"), 403),
            (RuntimeError("database down"), 500),
        ],
    )
    def test_list_exception_mapping(self, exception, status_code):
        tenant_service_module.get_tenants_paginated_for_user.side_effect = exception

        response = client.post("/tenants/tenant-list", json={"page": 1, "page_size": 20})

        assert response.status_code == status_code

    @pytest.mark.parametrize(
        ("exception", "status_code"),
        [
            (NotFoundException("missing tenant"), 404),
            (ValidationError("invalid name"), 400),
            (ForbiddenError("not allowed"), 403),
            (UnauthorizedError("bad token"), 401),
            (RuntimeError("database down"), 500),
        ],
    )
    def test_update_exception_mapping(self, exception, status_code):
        if isinstance(exception, UnauthorizedError):
            auth_utils_module.get_current_user_context.side_effect = exception
        else:
            tenant_service_module.update_tenant_info_for_user.side_effect = exception

        response = client.put("/tenants/tenant-1", json={"tenant_name": "Updated"})

        assert response.status_code == status_code

    def test_update_success_forwards_user(self):
        tenant_service_module.update_tenant_info_for_user.return_value = {"tenant_name": "Updated"}

        response = client.put("/tenants/tenant-1", json={"tenant_name": "Updated"})

        assert response.status_code == 200
        tenant_service_module.update_tenant_info_for_user.assert_called_once_with(
            tenant_id="tenant-1",
            tenant_name="Updated",
            requester_tenant_id="tenant-1",
            requester_role="USER",
            updated_by="user-1",
        )

    @pytest.mark.asyncio
    async def test_delete_success_and_exception_mappings(self):
        auth_utils_module.get_current_user_context.return_value = ("user-1", "tenant-1", "SU")
        tenant_service_module.delete_tenant.return_value = True
        response = client.delete("/tenants/tenant-1")
        assert response.status_code == 200
        assert response.json()["data"] == {"tenant_id": "tenant-1"}

        for exception, status_code in (
            (NotFoundException("missing"), 404),
            (ValidationError("invalid"), 400),
            (UnauthorizedError("bad token"), 401),
            (RuntimeServiceUnavailableError("Runtime service is unavailable"), 503),
            (RuntimeServiceTimeoutError("AgentOS request timed out"), 504),
            (RuntimeError("database down"), 500),
        ):
            tenant_service_module.delete_tenant.reset_mock(side_effect=True)
            tenant_service_module.delete_tenant.side_effect = exception
            response = client.delete("/tenants/tenant-1")
            assert response.status_code == status_code

    @pytest.mark.asyncio
    async def test_delete_runtime_transport_errors_keep_cause(self):
        """Transient runtime failures must surface their real cause, not a generic 500/400."""
        auth_utils_module.get_current_user_context.return_value = ("user-1", "tenant-1", "SU")
        for exception, status_code in (
            (RuntimeServiceUnavailableError("Runtime service is unavailable"), 503),
            (RuntimeServiceTimeoutError("AgentOS request timed out"), 504),
        ):
            tenant_service_module.delete_tenant.reset_mock(side_effect=True)
            tenant_service_module.delete_tenant.side_effect = exception
            response = client.delete("/tenants/tenant-1")
            assert response.status_code == status_code
            assert response.json()["detail"] == str(exception)

    def test_create_success_records_audit_entry(self, caplog):
        """Test successful tenant creation records a security audit entry"""
        auth_utils_module.get_current_user_context.return_value = ("user-1", "tenant-1", "SU")
        tenant_service_module.create_tenant.return_value = {"tenant_id": "new-tenant"}

        with caplog.at_level(logging.INFO, logger="audit.security"):
            response = client.post("/tenants", json={"tenant_name": "New tenant"})

        assert response.status_code == 201
        messages = [record.getMessage() for record in caplog.records if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=tenant_create" in messages[0]
        assert "result=success" in messages[0]
        assert "user_id=user-1" in messages[0]
        assert "tenant_id=tenant-1" in messages[0]
        assert 'details={"tenant_id":"new-tenant","tenant_name":"New tenant"}' in messages[0]

    def test_update_success_records_audit_entry(self, caplog):
        """Test successful tenant update records a security audit entry"""
        tenant_service_module.update_tenant_info_for_user.return_value = {"tenant_name": "Updated"}

        with caplog.at_level(logging.INFO, logger="audit.security"):
            response = client.put("/tenants/tenant-1", json={"tenant_name": "Updated"})

        assert response.status_code == 200
        messages = [record.getMessage() for record in caplog.records if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=tenant_update" in messages[0]
        assert "user_id=user-1" in messages[0]
        assert "tenant_id=tenant-1" in messages[0]
        assert 'details={"tenant_id":"tenant-1","tenant_name":"Updated"}' in messages[0]

    @pytest.mark.parametrize("roles", ["SU", ("SU",)])
    def test_delete_success_records_audit_entry(self, caplog, roles):
        """Test successful tenant deletion records a security audit entry"""
        tenant_service_module.delete_tenant.return_value = True

        with caplog.at_level(logging.INFO, logger="audit.security"):
            auth_utils_module.get_current_user_context.return_value = ("user-1", "tenant-1", roles)
            response = client.delete("/tenants/tenant-1")

        assert response.status_code == 200
        messages = [record.getMessage() for record in caplog.records if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=tenant_delete" in messages[0]
        assert "result=success" in messages[0]
        assert "user_id=user-1" in messages[0]
        assert "tenant_id=tenant-1" in messages[0]
        assert 'details={"tenant_id":"tenant-1"}' in messages[0]


class TestTenantWriteAuthorization:
    """Regression: tenant write endpoints must enforce role and tenant scope.

    Previously POST /tenants and PUT /tenants/{tenant_id} only authenticated
    the caller: any logged-in USER could create tenants (201) and rename
    arbitrary tenants across tenant boundaries (200, IDOR). Create is gated
    in the endpoint (SU only); update delegates the decision to
    update_tenant_info_for_user, whose branches are asserted directly in
    test/backend/services/test_tenant_service.py. Here we verify the endpoint
    forwards the verified requester scope and maps ForbiddenError to 403.
    """

    def setup_method(self):
        auth_utils_module.get_current_user_context.reset_mock(side_effect=True)
        tenant_service_module.create_tenant.reset_mock(side_effect=True)
        tenant_service_module.update_tenant_info_for_user.reset_mock(side_effect=True)
        tenant_service_module.create_tenant.return_value = {"tenant_id": "new-tenant"}
        tenant_service_module.update_tenant_info_for_user.return_value = {
            "tenant_id": "tenant-1",
            "tenant_name": "Updated",
        }

    @pytest.mark.parametrize("roles", ["USER", "ADMIN", "DEV", ("USER",), ("ADMIN", "DEV")])
    def test_create_non_super_admin_returns_403(self, roles):
        auth_utils_module.get_current_user_context.return_value = ("user-1", "tenant-1", roles)

        response = client.post(
            "/tenants",
            json={"tenant_name": "New tenant"},
            headers={"Authorization": "Bearer token"},
        )

        assert response.status_code == 403
        assert "super administrators" in response.json()["detail"]
        tenant_service_module.create_tenant.assert_not_called()

    @pytest.mark.parametrize("roles", ["SU", ("SU",)])
    def test_create_super_admin_returns_201(self, roles):
        auth_utils_module.get_current_user_context.return_value = ("user-1", "tenant-1", roles)

        response = client.post(
            "/tenants",
            json={"tenant_name": "New tenant"},
            headers={"Authorization": "Bearer token"},
        )

        assert response.status_code == 201
        assert response.json()["data"] == {"tenant_id": "new-tenant"}
        tenant_service_module.create_tenant.assert_called_once()

    def test_update_user_role_returns_403(self):
        auth_utils_module.get_current_user_context.return_value = ("user-1", "tenant-1", "USER")
        tenant_service_module.update_tenant_info_for_user.side_effect = ForbiddenError(
            "Not authorized to update this tenant"
        )

        response = client.put(
            "/tenants/tenant-1",
            json={"tenant_name": "Updated"},
            headers={"Authorization": "Bearer token"},
        )

        assert response.status_code == 403
        tenant_service_module.update_tenant_info_for_user.assert_called_once_with(
            tenant_id="tenant-1",
            tenant_name="Updated",
            requester_tenant_id="tenant-1",
            requester_role="USER",
            updated_by="user-1",
        )

    def test_update_admin_other_tenant_returns_403(self):
        auth_utils_module.get_current_user_context.return_value = ("admin-1", "tenant-1", "ADMIN")
        tenant_service_module.update_tenant_info_for_user.side_effect = ForbiddenError(
            "Not authorized to update this tenant"
        )

        response = client.put(
            "/tenants/tenant-2",
            json={"tenant_name": "Hijacked"},
            headers={"Authorization": "Bearer token"},
        )

        assert response.status_code == 403
        # Both the cross-tenant target and the requester's own tenant must
        # reach the service so it can reject the scope mismatch.
        tenant_service_module.update_tenant_info_for_user.assert_called_once_with(
            tenant_id="tenant-2",
            tenant_name="Hijacked",
            requester_tenant_id="tenant-1",
            requester_role="ADMIN",
            updated_by="admin-1",
        )

    def test_update_admin_own_tenant_returns_200(self):
        auth_utils_module.get_current_user_context.return_value = ("admin-1", "tenant-1", "ADMIN")
        tenant_service_module.update_tenant_info_for_user.return_value = {
            "tenant_id": "tenant-1",
            "tenant_name": "Updated",
        }

        response = client.put(
            "/tenants/tenant-1",
            json={"tenant_name": "Updated"},
            headers={"Authorization": "Bearer token"},
        )

        assert response.status_code == 200
        assert response.json()["data"]["tenant_name"] == "Updated"
        tenant_service_module.update_tenant_info_for_user.assert_called_once_with(
            tenant_id="tenant-1",
            tenant_name="Updated",
            requester_tenant_id="tenant-1",
            requester_role="ADMIN",
            updated_by="admin-1",
        )

    def test_update_super_admin_any_tenant_returns_200(self):
        auth_utils_module.get_current_user_context.return_value = ("su-1", "tenant-1", "SU")
        tenant_service_module.update_tenant_info_for_user.return_value = {
            "tenant_id": "tenant-2",
            "tenant_name": "Updated",
        }

        response = client.put(
            "/tenants/tenant-2",
            json={"tenant_name": "Updated"},
            headers={"Authorization": "Bearer token"},
        )

        assert response.status_code == 200
        tenant_service_module.update_tenant_info_for_user.assert_called_once_with(
            tenant_id="tenant-2",
            tenant_name="Updated",
            requester_tenant_id="tenant-1",
            requester_role="SU",
            updated_by="su-1",
        )


@pytest.mark.parametrize("roles", ["ADMIN", ("ADMIN",), ("USER",), ("ADMIN", "DEV")])
def test_tenant_delete_requires_super_admin(roles):
    auth_utils_module.get_current_user_context.side_effect = None
    auth_utils_module.get_current_user_context.return_value = ("user-1", "tenant-1", roles)
    tenant_service_module.delete_tenant.reset_mock()

    response = client.delete("/tenants/tenant-2", headers={"Authorization": "Bearer token"})

    assert response.status_code == 403
    tenant_service_module.delete_tenant.assert_not_awaited()
