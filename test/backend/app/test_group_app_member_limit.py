# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""HTTP projection of the member limit: the standard resource-limit answer, never a 400 or a 500."""
import importlib.machinery
import logging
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

from contracts.errors.exceptions import ValidationError  # noqa: E402
from management.api.identity.group import router  # noqa: E402
from management.db.identity.group import group_member_limit_error  # noqa: E402

API = "management.api.identity.group"
SERVICE = "management.services.permission.identity.groups"
HEADERS = {"Authorization": "Bearer token"}
LIMIT_ANSWER = {
    "code": "120104",
    "message": "Group member limit reached: maximum 1000 members per group",
    "details": {"resource": "group_members", "scope": "group", "limit": 1000, "current_count": 1000},
}


def _full_group():
    return group_member_limit_error(current_count=1000, limit=1000)


@pytest.fixture(scope="module")
def client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


# Every endpoint through which a membership can be written, paired with the
# service function the router calls for it.
MEMBER_WRITES = [
    pytest.param("POST", "/groups/7/members", {"user_id": "member-1"}, "add_user_to_single_group",
                 id="add-one-member"),
    pytest.param("PUT", "/groups/7/members", {"user_ids": ["member-1"]}, "update_group_members",
                 id="set-the-member-list"),
]


@pytest.mark.parametrize("method,path,body,service", MEMBER_WRITES)
def test_member_write_on_a_full_group_answers_the_resource_limit(client, method, path, body, service):
    """A full group is reported with the resource-limit code and details the frontend localizes."""
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.{service}", side_effect=_full_group()) as mock_service, \
         patch(f"{API}.record_security_event") as audit:
        response = client.request(method, path, json=body, headers=HEADERS)

    assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert response.json() == LIMIT_ANSWER
    mock_service.assert_called_once()
    # A refused write is not recorded as a change of membership.
    audit.assert_not_called()


@pytest.mark.parametrize("method,path,body,service", MEMBER_WRITES)
def test_member_write_keeps_its_validation_answer(client, method, path, body, service):
    """The limit handler is checked before the generic validation one it derives from."""
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.{service}", side_effect=ValidationError("Member does not belong to the tenant")):
        response = client.request(method, path, json=body, headers=HEADERS)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.json() == {"detail": "Member does not belong to the tenant"}


def test_batch_member_add_returns_the_limit_of_each_full_group(client):
    """The batch endpoint reports a full group as one failed row that carries the structured limit."""
    results = [
        {"group_id": 1, "user_id": "member-1", "already_member": False},
        {
            "group_id": 5,
            "user_id": "member-1",
            "error": "Group member limit reached: maximum 1000 members per group",
            "code": "120104",
            "details": {"resource": "group_members", "scope": "group", "limit": 1000, "current_count": 1000},
        },
    ]
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.add_user_to_groups", return_value=results):
        response = client.post(
            "/groups/members/batch", json={"user_id": "member-1", "group_ids": [1, 5]}, headers=HEADERS
        )

    assert response.status_code == HTTPStatus.OK
    assert response.json()["data"] == results


def test_group_creation_with_too_many_initial_members_answers_the_resource_limit(client, caplog):
    """Initial members that would overfill the new group refuse the whole creation."""
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.create_group", side_effect=_full_group()) as mock_create, \
         caplog.at_level(logging.WARNING, logger=API):
        response = client.post(
            "/groups",
            json={"tenant_id": "tenant-a", "group_name": "G5", "user_ids": ["member-1"]},
            headers=HEADERS,
        )

    assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert response.json() == LIMIT_ANSWER
    assert mock_create.call_args.kwargs["user_ids"] == ["member-1"]
    assert any("Group member limit" in record.getMessage() for record in caplog.records)
