# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""HTTP contract of the batch member removal endpoint."""
import importlib.machinery
import sys
import types
from http import HTTPStatus
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

# Mock external dependencies before importing
boto3_module = types.ModuleType("boto3")
boto3_module.client = MagicMock()
boto3_module.resource = MagicMock()
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
sys.modules['boto3'] = boto3_module
sys.modules['psycopg2'] = MagicMock()

storage_client_mock = MagicMock()
minio_mock = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config',
      return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate', lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock).start()
patch('elasticsearch.Elasticsearch', return_value=MagicMock()).start()

from contracts.errors.exceptions import (  # noqa: E402
    NotFoundException,
    UnauthorizedError,
    ValidationError,
)
from management.api.identity.group import router  # noqa: E402

API = "management.api.identity.group"
SERVICE = "management.services.permission.identity.groups"
PATH = "/groups/7/members/batch/delete"
HEADERS = {"Authorization": "Bearer token"}
BODY = {"user_ids": ["a", "b"]}
REMOVAL = {"group_id": 7, "removed_count": 2, "requested_count": 2}
ADMIN_OF_TENANT_A = {"user_id": "admin-a", "tenant_id": "tenant-a", "user_role": "ADMIN"}


@pytest.fixture(scope="module")
def client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_selected_members_are_removed_and_the_counts_are_returned(client):
    """The endpoint hands the selection to the service and returns what was removed."""
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.record_security_event") as mock_audit, \
         patch(f"{API}.remove_group_members", return_value=REMOVAL) as mock_service:
        response = client.post(PATH, json=BODY, headers=HEADERS)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {"message": "Group members removed successfully", "data": REMOVAL}
    mock_service.assert_called_once_with(group_id=7, user_ids=["a", "b"], current_user_id="admin-a")
    # The audit entry states how many memberships the request ended, so a
    # selection that was already partly gone is told apart from a full removal.
    mock_audit.assert_called_once()
    assert mock_audit.call_args.args == ("group_member_batch_remove",)
    audit_kwargs = mock_audit.call_args.kwargs
    assert audit_kwargs["user_id"] == "admin-a"
    assert audit_kwargs["tenant_id"] == "tenant-a"
    assert audit_kwargs["details"] == {
        "group_id": 7, "requested_count": 2, "removed_count": 2, "user_ids": ["a", "b"],
    }


def test_empty_selection_never_reaches_the_service(client):
    """A request without users fails validation before the caller is even looked up."""
    with patch(f"{API}.remove_group_members") as mock_service:
        response = client.post(PATH, json={"user_ids": []}, headers=HEADERS)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    mock_service.assert_not_called()


def test_role_rejection_keeps_the_session_of_a_signed_in_caller(client):
    """A signed-in caller without a management role is refused with 403.

    The frontend clears the Nexent session on 401, which is reserved for
    missing or expired credentials.
    """
    with patch(f"{API}.get_current_user_id", return_value=("user-1", "tenant-a")), \
         patch(f"{API}.remove_group_members",
               side_effect=UnauthorizedError("User role ('USER',) not authorized")):
        response = client.post(PATH, json=BODY, headers=HEADERS)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["detail"] == "User role ('USER',) not authorized"


def test_missing_group_is_not_found(client):
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.remove_group_members", side_effect=NotFoundException("Group 7 not found")):
        response = client.post(PATH, json=BODY, headers=HEADERS)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["detail"] == "Group 7 not found"


def test_service_validation_error_is_a_bad_request(client):
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.remove_group_members",
               side_effect=ValidationError("user_ids is required for batch member removal")):
        response = client.post(PATH, json=BODY, headers=HEADERS)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.json()["detail"] == "user_ids is required for batch member removal"


def test_unexpected_failure_leaks_no_internal_message(client):
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.remove_group_members", side_effect=Exception("Database connection failed")):
        response = client.post(PATH, json=BODY, headers=HEADERS)

    assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
    assert response.json()["detail"] == "Failed to remove group members"


def test_admin_cannot_remove_members_from_a_group_of_another_tenant(client):
    """The real service refuses a group outside the caller's tenant with a 404, and nothing is written."""
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{SERVICE}.get_user_tenant_by_user_id", return_value=ADMIN_OF_TENANT_A), \
         patch(f"{SERVICE}.query_groups",
               return_value={"group_id": 7, "tenant_id": "tenant-b", "group_path": "/7/"}), \
         patch(f"{SERVICE}.remove_users_from_group") as mock_db_write:
        response = client.post(PATH, json=BODY, headers=HEADERS)

    assert response.status_code == HTTPStatus.NOT_FOUND
    # The foreign tenant is never named in the answer.
    assert response.json()["detail"] == "Group 7 not found"
    mock_db_write.assert_not_called()


def test_su_removes_members_from_a_group_of_another_tenant(client):
    """SU is the platform administrator: the same request reaches the write."""
    with patch(f"{API}.get_current_user_id", return_value=("su-1", "platform")), \
         patch(f"{SERVICE}.get_user_tenant_by_user_id",
               return_value={"user_id": "su-1", "tenant_id": "platform", "user_role": "SU"}), \
         patch(f"{SERVICE}.query_groups",
               return_value={"group_id": 7, "tenant_id": "tenant-b", "group_path": "/7/"}), \
         patch(f"{SERVICE}.remove_users_from_group", return_value=1) as mock_db_write:
        response = client.post(PATH, json=BODY, headers=HEADERS)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["data"] == {"group_id": 7, "removed_count": 1, "requested_count": 2}
    mock_db_write.assert_called_once_with(group_id=7, user_ids=["a", "b"], updated_by="su-1")
