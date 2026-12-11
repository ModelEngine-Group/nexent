# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""HTTP projection of a cross-tenant group write: 404, never the 401 that signs a user out."""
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
minio_mock._ensure_bucket_exists = MagicMock()
minio_mock.client = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config',
      return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate', lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock).start()
patch('elasticsearch.Elasticsearch', return_value=MagicMock()).start()

from contracts.errors.exceptions import NotFoundException  # noqa: E402
from management.api.identity.group import router  # noqa: E402

API = "management.api.identity.group"
SERVICE = "management.services.permission.identity.groups"
HEADERS = {"Authorization": "Bearer token"}

ADMIN_OF_TENANT_A = {"user_id": "admin-a", "tenant_id": "tenant-a", "user_role": "ADMIN"}

CROSS_TENANT_WRITES = [
    pytest.param("PUT", "/groups/7", {"group_name": "Renamed"}, "update_group", id="update"),
    pytest.param("DELETE", "/groups/7", None, "delete_group", id="delete"),
    pytest.param("PUT", "/groups/7/parent", {"parent_group_id": None}, "move_group", id="move"),
    pytest.param("POST", "/groups/batch/delete", {"group_ids": [7]}, "batch_delete_groups",
                 id="batch-delete"),
    pytest.param("PUT", "/groups/batch/parent", {"group_ids": [7], "parent_group_id": 9},
                 "batch_move_groups", id="batch-move"),
]


@pytest.fixture(scope="module")
def client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


@pytest.mark.parametrize("method,path,body,service", CROSS_TENANT_WRITES)
def test_cross_tenant_group_write_is_not_found_not_unauthorized(client, method, path, body, service):
    """A tenant administrator acting on another tenant's group gets a 404.

    The frontend clears the session on 401, so a rejected write must never be
    answered as if the credential had expired.
    """
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.{service}", side_effect=NotFoundException("Group 7 not found")) as mock_service:
        response = client.request(method, path, json=body, headers=HEADERS)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["detail"] == "Group 7 not found"
    mock_service.assert_called_once()


@pytest.mark.parametrize("method,path,body,service", CROSS_TENANT_WRITES)
def test_group_writes_reach_the_service_for_an_authenticated_session(client, method, path,
                                                                      body, service):
    """The same requests are routed to the service once the caller is identified."""
    service_results = {
        "update_group": True,
        "delete_group": True,
        "move_group": {"group_id": 7, "parent_group_id": None, "group_path": "/7/", "updated_count": 1},
        "batch_delete_groups": {
            "deleted_group_ids": [7], "deleted_count": 1, "unbound_member_count": 0, "requested_count": 1,
        },
        "batch_move_groups": {"moved": [], "failed": [], "moved_count": 0, "failed_count": 0},
    }
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.{service}", return_value=service_results[service]) as mock_service:
        response = client.request(method, path, json=body, headers=HEADERS)

    assert response.status_code == HTTPStatus.OK
    assert mock_service.call_args.kwargs["user_id"] == "admin-a"


# Every shape of a creation request in another tenant. The tenant comes from
# the request body, so it is the one write where nothing but the caller's own
# record can tell which tenant was meant.
FOREIGN_TENANT_CREATIONS = [
    pytest.param({"tenant_id": "tenant-b", "group_name": "New"}, id="top-level"),
    pytest.param({"tenant_id": "tenant-b", "group_name": "New", "parent_group_id": 9},
                 id="under-a-parent"),
    pytest.param({"tenant_id": "tenant-b", "group_name": "New", "user_ids": ["member-1"]},
                 id="with-initial-members"),
]


@pytest.mark.parametrize("body", FOREIGN_TENANT_CREATIONS)
def test_admin_cannot_create_a_group_in_another_tenant(client, body):
    """An ADMIN naming another tenant in the body gets a 404 and nothing is written.

    The service runs unmocked here: the router hands it the tenant from the
    request body, and the service alone decides whether the caller may use it.
    The database is stubbed as well, so a request that slipped past the check
    would be answered with 201 instead of failing for want of a database.
    """
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{SERVICE}.get_user_tenant_by_user_id", return_value=ADMIN_OF_TENANT_A), \
         patch(f"{SERVICE}.get_user_tenant_in_tenant",
               return_value={"user_id": "member-1", "tenant_id": "tenant-b"}) as mock_in_tenant, \
         patch(f"{SERVICE}.get_db_session"), \
         patch(f"{SERVICE}.query_groups", return_value={}), \
         patch(f"{SERVICE}.add_group", return_value=12) as mock_add_group:
        response = client.post("/groups", json=body, headers=HEADERS)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["detail"] == "Tenant tenant-b not found"
    mock_in_tenant.assert_not_called()
    mock_add_group.assert_not_called()


def test_su_creates_a_group_in_another_tenant(client):
    """SU is the platform administrator: the same request reaches the write."""
    with patch(f"{API}.get_current_user_id", return_value=("su-1", "platform")), \
         patch(f"{SERVICE}.get_user_tenant_by_user_id",
               return_value={"user_id": "su-1", "tenant_id": "platform", "user_role": "SU"}), \
         patch(f"{SERVICE}.get_db_session"), \
         patch(f"{SERVICE}.add_group", return_value=12) as mock_add_group, \
         patch(f"{SERVICE}.query_groups", return_value={"group_id": 12, "group_path": "/12/"}):
        response = client.post(
            "/groups", json={"tenant_id": "tenant-b", "group_name": "New"}, headers=HEADERS
        )

    assert response.status_code == HTTPStatus.CREATED
    assert mock_add_group.call_args.kwargs["tenant_id"] == "tenant-b"
    assert mock_add_group.call_args.kwargs["created_by"] == "su-1"
