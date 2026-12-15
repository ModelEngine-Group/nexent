# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import types
import importlib.machinery
import pytest
from unittest.mock import patch, MagicMock, AsyncMock
import sys
import os
import logging
from typing import Optional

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

# Import exception classes and models
from contracts.errors.exceptions import NotFoundException, TenantResourceLimitError, ValidationError, UnauthorizedError
from contracts.identity import GroupCreateRequest, GroupUpdateRequest, GroupUserRequest, GroupListRequest, SetDefaultGroupRequest, GroupMembersUpdateRequest

# Import the modules we need
from fastapi.testclient import TestClient
from http import HTTPStatus
from fastapi import FastAPI

# Create a test client with a fresh FastAPI app
from management.api.identity.group import router

from management.services.permission.identity.session import authenticate
from permissions.models import CurrentUser

app = FastAPI()
app.include_router(router)
app.dependency_overrides[authenticate] = lambda: CurrentUser("actor", "platform", "SU")
client = TestClient(app)


class TestGroupCreation:
    """Test group creation endpoint"""

    def test_create_group_success(self):
        """Test successful group creation"""
        mock_group_info = {
            "group_id": 1,
            "group_name": "Test Group",
            "group_description": "Test Description",
            "tenant_id": "tenant-123",
            "created_by": "user-123"
        }

        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.create_group') as mock_create_group:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_create_group.return_value = mock_group_info

            request_data = {
                "tenant_id": "tenant-123",
                "group_name": "Test Group",
                "group_description": "Test Description"
            }

            response = client.post("/groups", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.CREATED
            data = response.json()
            assert data["message"] == "Group created successfully"
            assert data["data"] == mock_group_info
            mock_get_user.assert_called_once_with("Bearer token")
            mock_create_group.assert_called_once_with(
                tenant_id="tenant-123",
                group_name="Test Group",
                group_description="Test Description",
                user_id="user-123",
                parent_group_id=None,
                user_ids=None
            )

    def test_create_group_passes_parent_and_members(self):
        """Test that parent_group_id and user_ids reach the service layer"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.create_group') as mock_create_group:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_create_group.return_value = {
                "group_id": 9, "group_name": "Child", "group_description": None,
                "parent_group_id": 5, "group_path": "/5/9/",
            }

            response = client.post(
                "/groups",
                json={
                    "tenant_id": "tenant-123",
                    "group_name": "Child",
                    "parent_group_id": 5,
                    "user_ids": ["user-1", "user-2"],
                },
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.CREATED
            assert response.json()["data"]["parent_group_id"] == 5
            assert response.json()["data"]["group_path"] == "/5/9/"
            mock_create_group.assert_called_once_with(
                tenant_id="tenant-123",
                group_name="Child",
                group_description=None,
                user_id="user-123",
                parent_group_id=5,
                user_ids=["user-1", "user-2"]
            )

    def test_create_group_unauthorized(self):
        """Test group creation with unauthorized access"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user:
            mock_get_user.side_effect = UnauthorizedError("Invalid token")

            request_data = {
                "tenant_id": "tenant-123",
                "group_name": "Test Group",
                "group_description": "Test Description"
            }

            response = client.post("/groups", json=request_data, headers={"Authorization": "Bearer invalid"})

            assert response.status_code == HTTPStatus.UNAUTHORIZED
            data = response.json()
            assert "Invalid token" in data["detail"]

    def test_create_group_validation_error(self):
        """Test group creation with validation error from service layer"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.create_group') as mock_create_group:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_create_group.side_effect = ValidationError("Group name already exists")

            request_data = {
                "tenant_id": "tenant-123",
                "group_name": "Existing Group",
                "group_description": "Test Description"
            }

            response = client.post("/groups", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.BAD_REQUEST
            data = response.json()
            assert "Group name already exists" in data["detail"]

    def test_create_group_parent_not_found_returns_404(self):
        """Regression: a missing parent group must map to 404, not 500"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.create_group') as mock_create_group:
            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_create_group.side_effect = NotFoundException("Parent group 999 not found")

            response = client.post(
                "/groups",
                json={
                    "tenant_id": "tenant-123",
                    "group_name": "Child Group",
                    "parent_group_id": 999,
                },
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.NOT_FOUND
            assert "Parent group 999 not found" in response.json()["detail"]

    def test_create_group_limit_returns_standard_429_payload(self):
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.create_group') as mock_create_group:
            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_create_group.side_effect = TenantResourceLimitError(
                "Tenant group limit reached: maximum 1000 groups per tenant",
                resource="groups",
                scope="tenant",
                limit=1000,
                current_count=1000,
            )

            response = client.post(
                "/groups",
                json={
                    "tenant_id": "tenant-123",
                    "group_name": "Second Group",
                    "group_description": "Test Description",
                },
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS
            assert response.json()["code"] == "120104"
            assert response.json()["details"] == {
                "resource": "groups",
                "scope": "tenant",
                "limit": 1000,
                "current_count": 1000,
            }

    def test_create_group_unexpected_error(self):
        """Test group creation with unexpected error"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.create_group') as mock_create_group:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_create_group.side_effect = Exception("Database connection failed")

            request_data = {
                "tenant_id": "tenant-123",
                "group_name": "Test Group",
                "group_description": "Test Description"
            }

            response = client.post("/groups", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
            data = response.json()
            assert data["detail"] == "Failed to create group"


    def test_create_success_records_audit_entry(self, caplog):
        """Test successful group creation records a security audit entry"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.create_group') as mock_create:

            mock_get_user.return_value = ("admin-1", "tenant-1")
            mock_create.return_value = {"group_id": 7, "group_name": "QA"}

            with caplog.at_level(logging.INFO, logger="audit.security"):
                response = client.post(
                    "/groups",
                    headers={"Authorization": "Bearer token"},
                    json={"tenant_id": "tenant-1", "group_name": "QA"},
                )

        assert response.status_code == HTTPStatus.CREATED
        messages = [record.getMessage() for record in caplog.records if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=group_create" in messages[0]
        assert "result=success" in messages[0]
        assert "user_id=admin-1" in messages[0]
        assert "tenant_id=tenant-1" in messages[0]
        assert 'details={"tenant_id":"tenant-1","group_name":"QA"}' in messages[0]


class TestGroupRetrieval:
    """Test group retrieval endpoints"""

    def test_get_group_success(self):
        """Test successful group retrieval"""
        mock_group_info = {
            "group_id": 1,
            "group_name": "Test Group",
            "group_description": "Test Description",
            "tenant_id": "tenant-123"
        }

        with patch('management.api.identity.group.get_group_info') as mock_get_group:
            mock_get_group.return_value = mock_group_info

            response = client.get("/groups/1")

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Group retrieved successfully"
            assert data["data"] == mock_group_info
            mock_get_group.assert_called_once_with(1)

    def test_get_group_not_found(self):
        """Test group retrieval when group doesn't exist"""
        with patch('management.api.identity.group.get_group_info') as mock_get_group:
            mock_get_group.return_value = None

            response = client.get("/groups/999")

            assert response.status_code == HTTPStatus.NOT_FOUND
            data = response.json()
            assert "Group 999 not found" in data["detail"]

    def test_get_group_unexpected_error(self):
        """Test group retrieval with unexpected error"""
        with patch('management.api.identity.group.get_group_info') as mock_get_group:
            mock_get_group.side_effect = Exception("Database error")

            response = client.get("/groups/1")

            assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
            data = response.json()
            assert data["detail"] == "Failed to retrieve group"


class TestGroupListing:
    """Test group listing endpoint"""

    def test_get_groups_success_with_pagination(self):
        """Test successful group listing with pagination"""
        mock_groups = [
            {"group_id": 1, "group_name": "Group 1", "user_count": 5},
            {"group_id": 2, "group_name": "Group 2", "user_count": 3}
        ]
        mock_result = {"groups": mock_groups, "total": 2}

        with patch('management.api.identity.group.get_tenant_info') as mock_get_tenant, \
             patch('management.api.identity.group.get_groups_by_tenant') as mock_get_groups:

            mock_get_tenant.return_value = {"tenant_id": "tenant-123"}
            mock_get_groups.return_value = mock_result

            request_data = {
                "tenant_id": "tenant-123",
                "page": 1,
                "page_size": 20,
                "sort_by": "created_at",
                "sort_order": "desc"
            }

            response = client.post("/groups/list", json=request_data)

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Groups retrieved successfully"
            assert data["data"] == mock_groups
            assert data["total"] == 2
            assert data["pagination"]["page"] == 1
            assert data["pagination"]["page_size"] == 20
            assert data["pagination"]["total"] == 2
            assert data["pagination"]["total_pages"] == 1
            mock_get_groups.assert_called_once_with(
                tenant_id="tenant-123",
                page=1,
                page_size=20,
                sort_by="created_at",
                sort_order="desc"
            )

    def test_get_groups_passes_search_filter(self):
        """Test that the optional search filter reaches the service layer."""
        with patch('management.api.identity.group.get_tenant_info') as mock_get_tenant, \
             patch('management.api.identity.group.get_groups_by_tenant') as mock_get_groups:
            mock_get_tenant.return_value = {"tenant_id": "tenant-123"}
            mock_get_groups.return_value = {"groups": [], "total": 0}

            response = client.post(
                "/groups/list",
                json={"tenant_id": "tenant-123", "search": "engineering"},
            )

            assert response.status_code == HTTPStatus.OK
            mock_get_groups.assert_called_once_with(
                tenant_id="tenant-123", page=None, page_size=None,
                sort_by="created_at", sort_order="desc", search="engineering"
            )

    def test_get_groups_success_without_pagination(self):
        """Test successful group listing without pagination (returns all data)"""
        mock_groups = [
            {"group_id": 1, "group_name": "Group 1", "user_count": 5},
            {"group_id": 2, "group_name": "Group 2", "user_count": 3},
            {"group_id": 3, "group_name": "Group 3", "user_count": 7}
        ]
        mock_result = {"groups": mock_groups, "total": 3}

        with patch('management.api.identity.group.get_tenant_info') as mock_get_tenant, \
             patch('management.api.identity.group.get_groups_by_tenant') as mock_get_groups:

            mock_get_tenant.return_value = {"tenant_id": "tenant-123"}
            mock_get_groups.return_value = mock_result

            request_data = {
                "tenant_id": "tenant-123"
            }

            response = client.post("/groups/list", json=request_data)

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Groups retrieved successfully"
            assert data["data"] == mock_groups
            assert data["total"] == 3
            assert "pagination" not in data
            mock_get_groups.assert_called_once_with(
                tenant_id="tenant-123",
                page=None,
                page_size=None,
                sort_by="created_at",
                sort_order="desc"
            )

    def test_get_groups_success_with_only_page(self):
        """Test group listing with only page parameter (no pagination info in response)"""
        mock_groups = [
            {"group_id": 1, "group_name": "Group 1", "user_count": 5}
        ]
        mock_result = {"groups": mock_groups, "total": 1}

        with patch('management.api.identity.group.get_tenant_info') as mock_get_tenant, \
             patch('management.api.identity.group.get_groups_by_tenant') as mock_get_groups:

            mock_get_tenant.return_value = {"tenant_id": "tenant-123"}
            mock_get_groups.return_value = mock_result

            request_data = {
                "tenant_id": "tenant-123",
                "page": 1
            }

            response = client.post("/groups/list", json=request_data)

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Groups retrieved successfully"
            assert "pagination" not in data

    def test_get_groups_success_with_only_page_size(self):
        """Test group listing with only page_size parameter (no pagination info in response)"""
        mock_groups = [
            {"group_id": 1, "group_name": "Group 1", "user_count": 5}
        ]
        mock_result = {"groups": mock_groups, "total": 1}

        with patch('management.api.identity.group.get_tenant_info') as mock_get_tenant, \
             patch('management.api.identity.group.get_groups_by_tenant') as mock_get_groups:

            mock_get_tenant.return_value = {"tenant_id": "tenant-123"}
            mock_get_groups.return_value = mock_result

            request_data = {
                "tenant_id": "tenant-123",
                "page_size": 20
            }

            response = client.post("/groups/list", json=request_data)

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Groups retrieved successfully"
            assert "pagination" not in data

    def test_get_groups_success_with_asc_sort(self):
        """Test successful group listing with ascending sort order"""
        mock_groups = [
            {"group_id": 1, "group_name": "Group 1", "user_count": 5}
        ]
        mock_result = {"groups": mock_groups, "total": 1}

        with patch('management.api.identity.group.get_tenant_info') as mock_get_tenant, \
             patch('management.api.identity.group.get_groups_by_tenant') as mock_get_groups:

            mock_get_tenant.return_value = {"tenant_id": "tenant-123"}
            mock_get_groups.return_value = mock_result

            request_data = {
                "tenant_id": "tenant-123",
                "page": 1,
                "page_size": 20,
                "sort_by": "created_at",
                "sort_order": "asc"
            }

            response = client.post("/groups/list", json=request_data)

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Groups retrieved successfully"
            mock_get_groups.assert_called_once_with(
                tenant_id="tenant-123",
                page=1,
                page_size=20,
                sort_by="created_at",
                sort_order="asc"
            )

    def test_get_groups_success_with_custom_pagination(self):
        """Test successful group listing with custom pagination (multiple pages)"""
        mock_groups = [
            {"group_id": 2, "group_name": "Group 2", "user_count": 3}
        ]
        mock_result = {"groups": mock_groups, "total": 25}

        with patch('management.api.identity.group.get_tenant_info') as mock_get_tenant, \
             patch('management.api.identity.group.get_groups_by_tenant') as mock_get_groups:

            mock_get_tenant.return_value = {"tenant_id": "tenant-123"}
            mock_get_groups.return_value = mock_result

            request_data = {
                "tenant_id": "tenant-123",
                "page": 2,
                "page_size": 10
            }

            response = client.post("/groups/list", json=request_data)

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Groups retrieved successfully"
            assert data["pagination"]["page"] == 2
            assert data["pagination"]["page_size"] == 10
            assert data["pagination"]["total"] == 25
            assert data["pagination"]["total_pages"] == 3  # ceil(25/10) = 3

    def test_get_groups_tenant_not_found(self):
        """Test group listing when tenant doesn't exist"""
        with patch('management.api.identity.group.get_tenant_info') as mock_get_tenant:
            mock_get_tenant.side_effect = NotFoundException("Tenant not found")

            request_data = {
                "tenant_id": "invalid-tenant",
                "page": 1,
                "page_size": 20
            }

            response = client.post("/groups/list", json=request_data)

            assert response.status_code == HTTPStatus.NOT_FOUND
            data = response.json()
            assert "Tenant not found" in data["detail"]

    def test_get_groups_unexpected_error(self):
        """Test group listing with unexpected error"""
        with patch('management.api.identity.group.get_tenant_info') as mock_get_tenant, \
             patch('management.api.identity.group.get_groups_by_tenant') as mock_get_groups:

            mock_get_tenant.return_value = {"tenant_id": "tenant-123"}
            mock_get_groups.side_effect = Exception("Database error")

            request_data = {
                "tenant_id": "tenant-123",
                "page": 1,
                "page_size": 20
            }

            response = client.post("/groups/list", json=request_data)

            assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
            data = response.json()
            assert data["detail"] == "Failed to retrieve groups"


class TestGroupTree:
    """Test group tree endpoint"""

    def test_get_group_tree_success(self):
        """Test successful tree retrieval returns flat rows with hierarchy fields"""
        mock_rows = [
            {"group_id": 1, "group_name": "Root", "group_description": None,
             "parent_group_id": None, "group_path": "/1/", "user_count": 2},
            {"group_id": 5, "group_name": "Child", "group_description": "d",
             "parent_group_id": 1, "group_path": "/1/5/", "user_count": 0},
        ]
        with patch('management.api.identity.group.get_tenant_info') as mock_get_tenant, \
             patch('management.api.identity.group.get_group_tree') as mock_get_tree:
            mock_get_tenant.return_value = {"tenant_id": "tenant-123"}
            mock_get_tree.return_value = mock_rows

            response = client.post("/groups/tree", json={"tenant_id": "tenant-123"})

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Group tree retrieved successfully"
            assert data["data"] == mock_rows
            assert data["total"] == 2
            mock_get_tree.assert_called_once_with("tenant-123")

    def test_get_group_tree_requires_tenant_id(self):
        """Test tree request without tenant_id is rejected by validation"""
        response = client.post("/groups/tree", json={})
        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY

    def test_get_group_tree_tenant_not_found(self):
        """Test tree retrieval when tenant doesn't exist"""
        with patch('management.api.identity.group.get_tenant_info') as mock_get_tenant:
            mock_get_tenant.side_effect = NotFoundException("Tenant not found")

            response = client.post("/groups/tree", json={"tenant_id": "invalid-tenant"})

            assert response.status_code == HTTPStatus.NOT_FOUND
            assert "Tenant not found" in response.json()["detail"]

    def test_get_group_tree_unexpected_error(self):
        """Test tree retrieval with unexpected error"""
        with patch('management.api.identity.group.get_tenant_info') as mock_get_tenant, \
             patch('management.api.identity.group.get_group_tree') as mock_get_tree:
            mock_get_tenant.return_value = {"tenant_id": "tenant-123"}
            mock_get_tree.side_effect = Exception("Database error")

            response = client.post("/groups/tree", json={"tenant_id": "tenant-123"})

            assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
            assert response.json()["detail"] == "Failed to retrieve group tree"

    def test_get_group_tree_any_role_same_tenant(self):
        """Test a non-admin role can read the tree of its own tenant"""
        app.dependency_overrides[authenticate] = lambda: CurrentUser("user-1", "tenant-123", "USER")
        try:
            with patch('management.api.identity.group.get_tenant_info') as mock_get_tenant, \
                 patch('management.api.identity.group.get_group_tree') as mock_get_tree:
                mock_get_tenant.return_value = {"tenant_id": "tenant-123"}
                mock_get_tree.return_value = []

                response = client.post("/groups/tree", json={"tenant_id": "tenant-123"})

                assert response.status_code == HTTPStatus.OK
                assert response.json()["total"] == 0
        finally:
            app.dependency_overrides[authenticate] = lambda: CurrentUser("actor", "platform", "SU")

    def test_get_group_tree_cross_tenant_forbidden_for_non_su(self):
        """Test a non-SU caller cannot read another tenant's tree"""
        app.dependency_overrides[authenticate] = lambda: CurrentUser("user-1", "tenant-123", "ADMIN")
        try:
            response = client.post("/groups/tree", json={"tenant_id": "other-tenant"})
            assert response.status_code == HTTPStatus.FORBIDDEN
        finally:
            app.dependency_overrides[authenticate] = lambda: CurrentUser("actor", "platform", "SU")


class TestGroupUpdate:
    """Test group update endpoint"""

    def test_update_group_success(self):
        """Test successful group update"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.update_group') as mock_update_group:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_update_group.return_value = True

            request_data = {
                "group_name": "Updated Group",
                "group_description": "Updated Description"
            }

            response = client.put("/groups/1", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Group updated successfully"
            mock_update_group.assert_called_once_with(
                group_id=1,
                updates={"group_name": "Updated Group", "group_description": "Updated Description"},
                user_id="user-123"
            )

    def test_update_group_no_updates(self):
        """Test group update with no valid fields"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user:
            mock_get_user.return_value = ("user-123", "tenant-123")

            request_data = {}

            response = client.put("/groups/1", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.BAD_REQUEST
            data = response.json()
            assert "No valid fields provided for update" in data["detail"]

    def test_update_group_not_found(self):
        """Test group update when group doesn't exist"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.update_group') as mock_update_group:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_update_group.side_effect = NotFoundException("Group not found")

            request_data = {"group_name": "Updated Group"}

            response = client.put("/groups/999", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.NOT_FOUND
            data = response.json()
            assert "Group not found" in data["detail"]

    def test_update_group_unauthorized(self):
        """Test group update with unauthorized access"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user:
            mock_get_user.side_effect = UnauthorizedError("Invalid token")

            request_data = {"group_name": "Updated Group"}

            response = client.put("/groups/1", json=request_data, headers={"Authorization": "Bearer invalid"})

            assert response.status_code == HTTPStatus.UNAUTHORIZED
            data = response.json()
            assert "Invalid token" in data["detail"]


    def test_update_success_records_audit_entry(self, caplog):
        """Test successful group update records a security audit entry with the changed field names"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.update_group') as mock_update:

            mock_get_user.return_value = ("admin-1", "tenant-1")
            mock_update.return_value = True

            with caplog.at_level(logging.INFO, logger="audit.security"):
                response = client.put(
                    "/groups/7",
                    headers={"Authorization": "Bearer token"},
                    json={"group_name": "Renamed"},
                )

        assert response.status_code == HTTPStatus.OK
        messages = [record.getMessage() for record in caplog.records if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=group_update" in messages[0]
        assert "user_id=admin-1" in messages[0]
        assert 'details={"group_id":7,"updated_fields":["group_name"]}' in messages[0]


class TestGroupMove:
    """Test group move endpoint"""

    def test_move_group_success(self):
        """Test successful move returns the move result"""
        mock_result = {"group_id": 7, "parent_group_id": 5, "group_path": "/5/7/", "updated_count": 3}
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.move_group') as mock_move:
            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_move.return_value = mock_result

            response = client.put(
                "/groups/7/parent", json={"parent_group_id": 5}, headers={"Authorization": "Bearer token"}
            )

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Group moved successfully"
            assert data["data"] == mock_result
            mock_move.assert_called_once_with(group_id=7, new_parent_id=5, user_id="user-123")

    def test_move_group_to_top_level_with_explicit_null(self):
        """Test explicit null parent moves the group to top level"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.move_group') as mock_move:
            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_move.return_value = {"group_id": 7, "parent_group_id": None, "group_path": "/7/", "updated_count": 1}

            response = client.put(
                "/groups/7/parent", json={"parent_group_id": None}, headers={"Authorization": "Bearer token"}
            )

            assert response.status_code == HTTPStatus.OK
            mock_move.assert_called_once_with(group_id=7, new_parent_id=None, user_id="user-123")

    def test_move_group_requires_parent_field(self):
        """Test the parent_group_id field is required (missing differs from null)"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user:
            mock_get_user.return_value = ("user-123", "tenant-123")
            response = client.put("/groups/7/parent", json={}, headers={"Authorization": "Bearer token"})
            assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY

    def test_move_group_unauthorized(self):
        """Test move with invalid token"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user:
            mock_get_user.side_effect = UnauthorizedError("Invalid token")

            response = client.put(
                "/groups/7/parent", json={"parent_group_id": 5}, headers={"Authorization": "Bearer invalid"}
            )

            assert response.status_code == HTTPStatus.UNAUTHORIZED
            assert "Invalid token" in response.json()["detail"]

    def test_move_group_service_unauthorized(self):
        """Test move rejected for a non-admin role by the service layer"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.move_group') as mock_move:
            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_move.side_effect = UnauthorizedError("User role ('USER',) not authorized to move groups")

            response = client.put(
                "/groups/7/parent", json={"parent_group_id": 5}, headers={"Authorization": "Bearer token"}
            )

            assert response.status_code == HTTPStatus.UNAUTHORIZED

    def test_move_group_not_found(self):
        """Test move when group or new parent doesn't exist"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.move_group') as mock_move:
            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_move.side_effect = NotFoundException("Parent group 999 not found")

            response = client.put(
                "/groups/7/parent", json={"parent_group_id": 999}, headers={"Authorization": "Bearer token"}
            )

            assert response.status_code == HTTPStatus.NOT_FOUND
            assert "Parent group 999 not found" in response.json()["detail"]

    def test_move_group_validation_error(self):
        """Test move rejected by a hierarchy rule"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.move_group') as mock_move:
            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_move.side_effect = ValidationError("Cannot move a group under itself or its descendants")

            response = client.put(
                "/groups/7/parent", json={"parent_group_id": 7}, headers={"Authorization": "Bearer token"}
            )

            assert response.status_code == HTTPStatus.BAD_REQUEST
            assert "Cannot move a group under itself or its descendants" in response.json()["detail"]

    def test_move_group_rejected_with_payload(self):
        """Test a structured move rejection is returned as the JSON body, like single delete"""
        payload = {
            "reason": "SIBLING_NAME_DUPLICATE",
            "message": "Group name 'G' already exists under this parent",
        }
        error = ValidationError(payload["message"])
        error.payload = payload
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.move_group') as mock_move:
            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_move.side_effect = error

            response = client.put(
                "/groups/7/parent", json={"parent_group_id": 5}, headers={"Authorization": "Bearer token"}
            )

            assert response.status_code == HTTPStatus.BAD_REQUEST
            assert response.json() == payload

    def test_move_group_unexpected_error(self):
        """Test move with unexpected error"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.move_group') as mock_move:
            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_move.side_effect = Exception("Database connection failed")

            response = client.put(
                "/groups/7/parent", json={"parent_group_id": 5}, headers={"Authorization": "Bearer token"}
            )

            assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
            assert response.json()["detail"] == "Failed to move group"

    def test_move_success_records_audit_entry(self, caplog):
        """Test successful move records a security audit entry"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.move_group') as mock_move:
            mock_get_user.return_value = ("admin-1", "tenant-1")
            mock_move.return_value = {"group_id": 7, "parent_group_id": 5, "group_path": "/5/7/", "updated_count": 2}

            with caplog.at_level(logging.INFO, logger="audit.security"):
                response = client.put(
                    "/groups/7/parent",
                    headers={"Authorization": "Bearer token"},
                    json={"parent_group_id": 5},
                )

        assert response.status_code == HTTPStatus.OK
        messages = [record.getMessage() for record in caplog.records if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=group_move" in messages[0]
        assert "result=success" in messages[0]
        assert "user_id=admin-1" in messages[0]
        assert 'details={"group_id":7,"parent_group_id":5}' in messages[0]


class TestGroupDeletion:
    """Test group deletion endpoint"""

    def test_delete_group_success(self):
        """Test successful group deletion"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.delete_group') as mock_delete_group:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_delete_group.return_value = True

            response = client.delete("/groups/1", headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Group deleted successfully"
            mock_delete_group.assert_called_once_with(group_id=1, user_id="user-123")

    def test_delete_group_not_found(self):
        """Test group deletion when group doesn't exist"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.delete_group') as mock_delete_group:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_delete_group.side_effect = NotFoundException("Group not found")

            response = client.delete("/groups/999", headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.NOT_FOUND
            data = response.json()
            assert "Group not found" in data["detail"]

    def test_delete_group_validation_error(self):
        """Test group deletion with validation error"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.delete_group') as mock_delete_group:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_delete_group.side_effect = ValidationError("Cannot delete group with active members")

            response = client.delete("/groups/1", headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.BAD_REQUEST
            data = response.json()
            assert "Cannot delete group with active members" in data["detail"]

    def test_delete_group_rejected_with_children_payload(self):
        """Test structured HAS_CHILDREN rejection is returned as the JSON body"""
        payload = {
            "reason": "HAS_CHILDREN",
            "child_count": 2,
            "member_count": 3,
            "member_names": ["Zhang Wei", "Li Na", "Wang Fang"],
            "message": (
                "Group still has 2 child groups and 3 members: Zhang Wei, Li Na, Wang Fang. "
                "Delete or move the child groups and remove the members first"
            ),
        }
        error = ValidationError(payload["message"])
        error.payload = payload
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.delete_group') as mock_delete_group:
            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_delete_group.side_effect = error

            response = client.delete("/groups/1", headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.BAD_REQUEST
            assert response.json() == payload

    def test_delete_group_rejected_with_members_payload(self):
        """Test structured HAS_MEMBERS rejection carries count and display names"""
        payload = {
            "reason": "HAS_MEMBERS",
            "member_count": 3,
            "member_names": ["Zhang Wei", "Li Na", "Wang Fang"],
            "message": "Group still has 3 members: Zhang Wei, Li Na, Wang Fang. Remove them first",
        }
        error = ValidationError(payload["message"])
        error.payload = payload
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.delete_group') as mock_delete_group:
            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_delete_group.side_effect = error

            response = client.delete("/groups/1", headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.BAD_REQUEST
            assert response.json() == payload


    def test_delete_success_records_audit_entry(self, caplog):
        """Test successful group deletion records a security audit entry"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.delete_group') as mock_delete:

            mock_get_user.return_value = ("admin-1", "tenant-1")
            mock_delete.return_value = True

            with caplog.at_level(logging.INFO, logger="audit.security"):
                response = client.delete("/groups/7", headers={"Authorization": "Bearer token"})

        assert response.status_code == HTTPStatus.OK
        messages = [record.getMessage() for record in caplog.records if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=group_delete" in messages[0]
        assert "result=success" in messages[0]
        assert "user_id=admin-1" in messages[0]
        assert 'details={"group_id":7}' in messages[0]


class TestGroupMembership:
    """Test group membership endpoints"""

    def test_add_user_to_group_success(self):
        """Test successful user addition to group"""
        mock_result = {"user_id": "user-123", "group_id": 1}

        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.add_user_to_single_group') as mock_add_user:

            mock_get_user.return_value = ("user-456", "tenant-123")
            mock_add_user.return_value = mock_result

            request_data = {"user_id": "user-123"}

            response = client.post("/groups/1/members", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "User added to group successfully"
            assert data["data"] == mock_result

    def test_add_user_to_group_invalid_request(self):
        """Test user addition with invalid request (group_ids provided)"""
        request_data = {
            "user_id": "user-123",
            "group_ids": [1, 2]
        }

        response = client.post("/groups/1/members", json=request_data, headers={"Authorization": "Bearer token"})

        assert response.status_code == HTTPStatus.BAD_REQUEST
        data = response.json()
        assert "group_ids should not be provided" in data["detail"]

    def test_add_user_to_group_not_found(self):
        """Test user addition when group or user doesn't exist"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.add_user_to_single_group') as mock_add_user:

            mock_get_user.return_value = ("user-456", "tenant-123")
            mock_add_user.side_effect = NotFoundException("Group not found")

            request_data = {"user_id": "user-123"}

            response = client.post("/groups/999/members", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.NOT_FOUND
            data = response.json()
            assert "Group not found" in data["detail"]

    def test_remove_user_from_group_success(self):
        """Test successful user removal from group"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.remove_user_from_single_group') as mock_remove_user:

            mock_get_user.return_value = ("user-456", "tenant-123")
            mock_remove_user.return_value = True

            response = client.delete("/groups/1/members/user-123", headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "User removed from group successfully"

    def test_remove_user_from_group_not_found(self):
        """Test user removal when group or user doesn't exist"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.remove_user_from_single_group') as mock_remove_user:

            mock_get_user.return_value = ("user-456", "tenant-123")
            mock_remove_user.side_effect = NotFoundException("User not in group")

            response = client.delete("/groups/1/members/user-999", headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.NOT_FOUND
            data = response.json()
            assert "User not in group" in data["detail"]

    def test_get_group_users_success(self):
        """Test successful retrieval of group users"""
        mock_users = [
            {"user_id": "user-1", "email": "user1@example.com"},
            {"user_id": "user-2", "email": "user2@example.com"}
        ]

        with patch('management.api.identity.group.get_group_users') as mock_get_users:
            mock_get_users.return_value = mock_users

            response = client.get("/groups/1/members")

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Group users retrieved successfully"
            assert data["data"] == mock_users

    def test_get_group_users_not_found(self):
        """Test group users retrieval when group doesn't exist"""
        with patch('management.api.identity.group.get_group_users') as mock_get_users:
            mock_get_users.side_effect = NotFoundException("Group not found")

            response = client.get("/groups/999/members")

            assert response.status_code == HTTPStatus.NOT_FOUND
            data = response.json()
            assert "Group not found" in data["detail"]

    def test_update_group_members_success(self):
        """Test successful group members update"""
        mock_result = {
            "added": 2,
            "removed": 1,
            "unchanged": 3
        }

        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.update_group_members') as mock_update_members:

            mock_get_user.return_value = ("user-456", "tenant-123")
            mock_update_members.return_value = mock_result

            request_data = {
                "user_ids": ["user-1", "user-2", "user-3"]
            }

            response = client.put("/groups/1/members", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Group members updated successfully"
            assert data["data"] == mock_result
            mock_update_members.assert_called_once_with(
                group_id=1,
                user_ids=["user-1", "user-2", "user-3"],
                current_user_id="user-456"
            )

    def test_update_group_members_not_found(self):
        """Test group members update when group doesn't exist"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.update_group_members') as mock_update_members:

            mock_get_user.return_value = ("user-456", "tenant-123")
            mock_update_members.side_effect = NotFoundException("Group not found")

            request_data = {"user_ids": ["user-1", "user-2"]}

            response = client.put("/groups/999/members", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.NOT_FOUND
            data = response.json()
            assert "Group not found" in data["detail"]

    def test_update_group_members_validation_error(self):
        """Test group members update with validation error"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.update_group_members') as mock_update_members:

            mock_get_user.return_value = ("user-456", "tenant-123")
            mock_update_members.side_effect = ValidationError("Invalid user IDs provided")

            request_data = {"user_ids": ["invalid-user"]}

            response = client.put("/groups/1/members", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.BAD_REQUEST
            data = response.json()
            assert "Invalid user IDs provided" in data["detail"]

    def test_update_group_members_unauthorized(self):
        """Test group members update with unauthorized access"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user:
            mock_get_user.side_effect = UnauthorizedError("Invalid token")

            request_data = {"user_ids": ["user-1", "user-2"]}

            response = client.put("/groups/1/members", json=request_data, headers={"Authorization": "Bearer invalid"})

            assert response.status_code == HTTPStatus.UNAUTHORIZED
            data = response.json()
            assert "Invalid token" in data["detail"]

    def test_update_group_members_service_unauthorized(self):
        """Test group members update with service-level unauthorized error"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.update_group_members') as mock_update_members:

            mock_get_user.return_value = ("user-456", "tenant-123")
            mock_update_members.side_effect = UnauthorizedError("User does not have permission to update group members")

            request_data = {"user_ids": ["user-1", "user-2"]}

            response = client.put("/groups/1/members", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.UNAUTHORIZED
            data = response.json()
            assert "User does not have permission to update group members" in data["detail"]

    def test_update_group_members_unexpected_error(self):
        """Test group members update with unexpected error"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.update_group_members') as mock_update_members:

            mock_get_user.return_value = ("user-456", "tenant-123")
            mock_update_members.side_effect = Exception("Database connection failed")

            request_data = {"user_ids": ["user-1", "user-2"]}

            response = client.put("/groups/1/members", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
            data = response.json()
            assert data["detail"] == "Failed to update group members"


    def test_add_member_success_records_audit_entry(self, caplog):
        """Test successful member addition records who added which user to which group"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.add_user_to_single_group') as mock_add_user:

            mock_get_user.return_value = ("admin-1", "tenant-1")
            mock_add_user.return_value = {"added": True}

            with caplog.at_level(logging.INFO, logger="audit.security"):
                response = client.post(
                    "/groups/7/members",
                    headers={"Authorization": "Bearer token"},
                    json={"user_id": "user-9"},
                )

        assert response.status_code == HTTPStatus.OK
        messages = [record.getMessage() for record in caplog.records if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=group_member_add" in messages[0]
        assert "result=success" in messages[0]
        assert "user_id=admin-1" in messages[0]
        assert 'details={"target_user_id":"user-9","group_id":7}' in messages[0]

    def test_remove_member_success_records_audit_entry(self, caplog):
        """Test successful member removal records who removed which user from which group"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.remove_user_from_single_group') as mock_remove_user:

            mock_get_user.return_value = ("admin-1", "tenant-1")
            mock_remove_user.return_value = True

            with caplog.at_level(logging.INFO, logger="audit.security"):
                response = client.delete(
                    "/groups/7/members/user-9",
                    headers={"Authorization": "Bearer token"},
                )

        assert response.status_code == HTTPStatus.OK
        messages = [record.getMessage() for record in caplog.records if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=group_member_remove" in messages[0]
        assert "user_id=admin-1" in messages[0]
        assert 'details={"target_user_id":"user-9","group_id":7}' in messages[0]

    def test_update_members_success_records_audit_entry(self, caplog):
        """Test setting the exact member list records the group and the bounded user ids"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.update_group_members') as mock_update_members:

            mock_get_user.return_value = ("admin-1", "tenant-1")
            mock_update_members.return_value = {"added": 2, "removed": 1}

            with caplog.at_level(logging.INFO, logger="audit.security"):
                response = client.put(
                    "/groups/7/members",
                    headers={"Authorization": "Bearer token"},
                    json={"user_ids": ["u-1", "u-2"]},
                )

        assert response.status_code == HTTPStatus.OK
        messages = [record.getMessage() for record in caplog.records if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=group_member_update" in messages[0]
        assert 'details={"group_id":7,"user_count":2,"user_ids":["u-1","u-2"]}' in messages[0]


class TestBatchGroupMembership:
    """Test batch group membership endpoint"""

    def test_add_user_to_groups_success(self):
        """Test successful batch user addition to groups"""
        mock_results = [
            {"user_id": "user-123", "group_id": 1, "success": True},
            {"user_id": "user-123", "group_id": 2, "success": True}
        ]

        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.add_user_to_groups') as mock_add_batch:

            mock_get_user.return_value = ("user-456", "tenant-123")
            mock_add_batch.return_value = mock_results

            request_data = {
                "user_id": "user-123",
                "group_ids": [1, 2]
            }

            response = client.post("/groups/members/batch", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Batch user addition completed"
            assert data["data"] == mock_results

    def test_add_user_to_groups_invalid_request(self):
        """Test batch user addition with invalid request (no group_ids)"""
        request_data = {"user_id": "user-123"}

        response = client.post("/groups/members/batch", json=request_data, headers={"Authorization": "Bearer token"})

        assert response.status_code == HTTPStatus.BAD_REQUEST
        data = response.json()
        assert "group_ids is required for batch operations" in data["detail"]

    def test_add_user_to_groups_validation_error(self):
        """Test batch user addition with validation error"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.add_user_to_groups') as mock_add_batch:

            mock_get_user.return_value = ("user-456", "tenant-123")
            mock_add_batch.side_effect = ValidationError("Invalid group IDs")

            request_data = {
                "user_id": "user-123",
                "group_ids": [1, 2]
            }

            response = client.post("/groups/members/batch", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.BAD_REQUEST
            data = response.json()
            assert "Invalid group IDs" in data["detail"]


    def test_batch_add_success_records_audit_entry(self, caplog):
        """Test batch membership addition records the user and the bounded group ids"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.add_user_to_groups') as mock_add_user_groups:

            mock_get_user.return_value = ("admin-1", "tenant-1")
            mock_add_user_groups.return_value = [{"added": True}, {"added": True}]

            with caplog.at_level(logging.INFO, logger="audit.security"):
                response = client.post(
                    "/groups/members/batch",
                    headers={"Authorization": "Bearer token"},
                    json={"user_id": "user-9", "group_ids": [3, 4]},
                )

        assert response.status_code == HTTPStatus.OK
        messages = [record.getMessage() for record in caplog.records if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=group_member_batch_add" in messages[0]
        assert "user_id=admin-1" in messages[0]
        assert 'details={"target_user_id":"user-9","group_count":2,"group_ids":[3,4]}' in messages[0]


class TestDefaultGroupManagement:
    """Test default group management endpoints"""

    def test_get_tenant_default_group_success(self):
        """Test successful retrieval of tenant default group"""
        with patch('management.api.identity.group.get_tenant_default_group_id') as mock_get_default:
            mock_get_default.return_value = 1

            response = client.get("/groups/tenants/tenant-123/default")

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Default group ID retrieved successfully"
            assert data["data"]["tenant_id"] == "tenant-123"
            assert data["data"]["default_group_id"] == 1

    def test_get_tenant_default_group_unexpected_error(self):
        """Test tenant default group retrieval with unexpected error"""
        with patch('management.api.identity.group.get_tenant_default_group_id') as mock_get_default:
            mock_get_default.side_effect = Exception("Database error")

            response = client.get("/groups/tenants/tenant-123/default")

            assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
            data = response.json()
            assert data["detail"] == "Failed to retrieve default group"

    def test_set_tenant_default_group_success(self):
        """Test successful setting of tenant default group"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.set_tenant_default_group_id') as mock_set_default:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_set_default.return_value = True

            request_data = {"default_group_id": 2}

            response = client.put("/groups/tenants/tenant-123/default", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Default group set successfully"
            assert data["data"]["tenant_id"] == "tenant-123"
            assert data["data"]["default_group_id"] == 2

    def test_set_tenant_default_group_validation_error(self):
        """Test setting tenant default group with validation error"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.set_tenant_default_group_id') as mock_set_default:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_set_default.side_effect = ValidationError("Group does not belong to tenant")

            request_data = {"default_group_id": 999}

            response = client.put("/groups/tenants/tenant-123/default", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.BAD_REQUEST
            data = response.json()
            assert "Group does not belong to tenant" in data["detail"]

    def test_set_tenant_default_group_not_found(self):
        """Test setting tenant default group when tenant doesn't exist"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.set_tenant_default_group_id') as mock_set_default:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_set_default.side_effect = NotFoundException("Tenant not found")

            request_data = {"default_group_id": 2}

            response = client.put("/groups/tenants/invalid-tenant/default", json=request_data, headers={"Authorization": "Bearer token"})

            assert response.status_code == HTTPStatus.NOT_FOUND
            data = response.json()
            assert "Tenant not found" in data["detail"]

    def test_set_default_success_records_audit_entry(self, caplog):
        """Test setting the tenant default group records a security audit entry"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.set_tenant_default_group_id') as mock_set_default:

            mock_get_user.return_value = ("admin-1", "tenant-1")
            mock_set_default.return_value = True

            with caplog.at_level(logging.INFO, logger="audit.security"):
                response = client.put(
                    "/groups/tenants/tenant-1/default",
                    headers={"Authorization": "Bearer token"},
                    json={"default_group_id": 7},
                )

        assert response.status_code == HTTPStatus.OK
        messages = [record.getMessage() for record in caplog.records if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=group_default_set" in messages[0]
        assert "result=success" in messages[0]
        assert "user_id=admin-1" in messages[0]
        assert 'details={"tenant_id":"tenant-1","default_group_id":7}' in messages[0]


class TestGroupBatchDelete:
    """Test the cascade batch delete endpoint"""

    def test_batch_delete_groups_success(self):
        """Cascade delete returns every removed group and the unbound member count"""
        result = {
            "deleted_group_ids": [5, 6, 7],
            "deleted_count": 3,
            "unbound_member_count": 4,
            "requested_count": 1,
        }
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_delete_groups') as mock_batch_delete:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_delete.return_value = result

            response = client.post(
                "/groups/batch/delete",
                json={"group_ids": [5]},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Groups deleted successfully"
            assert data["data"] == result
            mock_batch_delete.assert_called_once_with(
                group_ids=[5], user_id="user-123",
                expected_group_ids=None, expected_member_binding_count=None,
            )

    def test_batch_delete_groups_rejects_empty_selection(self):
        """An empty group_ids list fails schema validation before reaching the service"""
        response = client.post(
            "/groups/batch/delete",
            json={"group_ids": []},
            headers={"Authorization": "Bearer token"},
        )

        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY

    def test_batch_delete_groups_not_found(self):
        """None of the requested groups exists"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_delete_groups') as mock_batch_delete:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_delete.side_effect = NotFoundException("None of the requested groups were found")

            response = client.post(
                "/groups/batch/delete",
                json={"group_ids": [999]},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.NOT_FOUND
            assert "None of the requested groups were found" in response.json()["detail"]

    def test_batch_delete_groups_unauthorized(self):
        """A non-manager cannot cascade delete"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_delete_groups') as mock_batch_delete:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_delete.side_effect = UnauthorizedError("not authorized to delete groups")

            response = client.post(
                "/groups/batch/delete",
                json={"group_ids": [5]},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.UNAUTHORIZED

    def test_batch_delete_groups_validation_error(self):
        """A validation error from the service is a 400 carrying its reason"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_delete_groups') as mock_batch_delete:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_delete.side_effect = ValidationError("group_ids is required for batch deletion")

            response = client.post(
                "/groups/batch/delete",
                json={"group_ids": [5]},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.BAD_REQUEST
            assert "group_ids is required for batch deletion" in response.json()["detail"]

    def test_batch_delete_groups_unexpected_error(self):
        """An unexpected failure is a generic 500 that leaks no internal message"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_delete_groups') as mock_batch_delete:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_delete.side_effect = Exception("Database connection failed")

            response = client.post(
                "/groups/batch/delete",
                json={"group_ids": [5]},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
            assert response.json()["detail"] == "Failed to delete groups"

    def test_batch_delete_groups_passes_the_confirmed_scope(self):
        """The optional expected-scope fields reach the service unchanged."""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_delete_groups') as mock_batch_delete:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_delete.return_value = {
                "deleted_group_ids": [5, 6], "deleted_count": 2,
                "unbound_member_count": 1, "requested_count": 1,
            }

            response = client.post(
                "/groups/batch/delete",
                json={"group_ids": [5], "expected_group_ids": [5, 6], "expected_member_binding_count": 1},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.OK
            mock_batch_delete.assert_called_once_with(
                group_ids=[5], user_id="user-123",
                expected_group_ids=[5, 6], expected_member_binding_count=1,
            )

    def test_batch_delete_groups_scope_changed_maps_to_409_with_payload(self):
        """A confirmed scope that changed under the lock is a 409 carrying the structured reason."""
        payload = {
            "reason": "SCOPE_CHANGED",
            "group_ids": [5, 6],
            "member_binding_count": 2,
            "message": "The deletion scope changed since it was previewed; review the impact and confirm again",
        }
        error = ValidationError(payload["message"])
        error.payload = payload
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_delete_groups') as mock_batch_delete:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_delete.side_effect = error

            response = client.post(
                "/groups/batch/delete",
                json={"group_ids": [5], "expected_group_ids": [5]},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.CONFLICT
            assert response.json() == payload

    def test_batch_delete_groups_structured_payload_maps_to_400(self):
        """A non-scope structured rejection keeps the 400 + payload shape of the single delete."""
        payload = {"reason": "HAS_MEMBERS", "member_count": 2, "message": "Remove them first"}
        error = ValidationError(payload["message"])
        error.payload = payload
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_delete_groups') as mock_batch_delete:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_delete.side_effect = error

            response = client.post(
                "/groups/batch/delete",
                json={"group_ids": [5]},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.BAD_REQUEST
            assert response.json() == payload


class TestGroupBatchMove:
    """Test the batch move endpoint"""

    def test_batch_move_groups_success(self):
        """All groups move and the response reports no failures"""
        result = {
            "moved": [{"group_id": 5, "updated_count": 1}, {"group_id": 6, "updated_count": 3}],
            "failed": [],
            "moved_count": 2,
            "failed_count": 0,
        }
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_move_groups') as mock_batch_move:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_move.return_value = result

            response = client.put(
                "/groups/batch/parent",
                json={"group_ids": [5, 6], "parent_group_id": 9},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Groups moved successfully"
            assert data["data"] == result
            mock_batch_move.assert_called_once_with(
                group_ids=[5, 6], new_parent_id=9, user_id="user-123"
            )

    def test_batch_move_groups_to_top_level(self):
        """Explicit null parent is forwarded as None, not rejected"""
        result = {"moved": [{"group_id": 5, "updated_count": 1}], "failed": [], "moved_count": 1, "failed_count": 0}
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_move_groups') as mock_batch_move:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_move.return_value = result

            response = client.put(
                "/groups/batch/parent",
                json={"group_ids": [5], "parent_group_id": None},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.OK
            assert mock_batch_move.call_args.kwargs["new_parent_id"] is None

    def test_batch_move_groups_partial_failure_is_http_ok(self):
        """Per-group rejections stay a 200 so the UI can list them"""
        result = {
            "moved": [{"group_id": 5, "updated_count": 1}],
            "failed": [{"group_id": 6, "reason": "exceeds max level"}],
            "moved_count": 1,
            "failed_count": 1,
        }
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_move_groups') as mock_batch_move:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_move.return_value = result

            response = client.put(
                "/groups/batch/parent",
                json={"group_ids": [5, 6], "parent_group_id": 9},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.OK
            assert response.json()["data"]["failed"] == [{"group_id": 6, "reason": "exceeds max level"}]

    def test_batch_move_groups_rejects_empty_selection(self):
        """An empty group_ids list fails schema validation"""
        response = client.put(
            "/groups/batch/parent",
            json={"group_ids": [], "parent_group_id": 9},
            headers={"Authorization": "Bearer token"},
        )

        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY

    def test_batch_move_route_is_not_swallowed_by_group_id_path(self):
        """PUT /groups/batch/parent must not be parsed as group_id='batch'.

        The literal route is registered before PUT /{group_id}/parent; if the
        order ever regresses the wildcard wins and the int conversion of
        "batch" fails, so this asserts the real endpoint answered.
        """
        result = {"moved": [], "failed": [], "moved_count": 0, "failed_count": 0}
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_move_groups') as mock_batch_move:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_move.return_value = result

            response = client.put(
                "/groups/batch/parent",
                json={"group_ids": [5], "parent_group_id": 9},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code != HTTPStatus.UNPROCESSABLE_ENTITY
            mock_batch_move.assert_called_once()

    def test_batch_move_groups_unauthorized(self):
        """A non-manager cannot batch move"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_move_groups') as mock_batch_move:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_move.side_effect = UnauthorizedError("not authorized to move groups")

            response = client.put(
                "/groups/batch/parent",
                json={"group_ids": [5], "parent_group_id": 9},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.UNAUTHORIZED

    def test_batch_move_groups_not_found(self):
        """An unknown operator is rejected before any group is looked up"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_move_groups') as mock_batch_move:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_move.side_effect = NotFoundException("User user-123 not found")

            response = client.put(
                "/groups/batch/parent",
                json={"group_ids": [5], "parent_group_id": 9},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.NOT_FOUND
            assert "User user-123 not found" in response.json()["detail"]

    def test_batch_move_groups_validation_error(self):
        """A validation error from the service is a 400 carrying its reason"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_move_groups') as mock_batch_move:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_move.side_effect = ValidationError("group_ids is required for batch moving")

            response = client.put(
                "/groups/batch/parent",
                json={"group_ids": [5], "parent_group_id": 9},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.BAD_REQUEST
            assert "group_ids is required for batch moving" in response.json()["detail"]

    def test_batch_move_groups_unexpected_error(self):
        """An unexpected failure is a generic 500 that leaks no internal message"""
        with patch('management.api.identity.group.get_current_user_id') as mock_get_user, \
             patch('management.api.identity.group.batch_move_groups') as mock_batch_move:

            mock_get_user.return_value = ("user-123", "tenant-123")
            mock_batch_move.side_effect = Exception("Database connection failed")

            response = client.put(
                "/groups/batch/parent",
                json={"group_ids": [5], "parent_group_id": 9},
                headers={"Authorization": "Bearer token"},
            )

            assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
            assert response.json()["detail"] == "Failed to move groups"
