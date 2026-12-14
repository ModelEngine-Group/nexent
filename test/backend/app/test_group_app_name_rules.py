# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""HTTP projection of the group name rules: a name that breaks them is a 422 and never reaches the service."""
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

from management.api.identity.group import router  # noqa: E402

API = "management.api.identity.group"
HEADERS = {"Authorization": "Bearer token"}

# Names that used to be accepted: a blank one was stored, a long one failed
# inside the database with a 500 and the separator broke the displayed path.
UNACCEPTABLE_NAMES = [
    pytest.param({"group_name": "   "}, id="spaces-only"),
    pytest.param({"group_name": "x" * 101}, id="one-character-too-long"),
    pytest.param({"group_name": "R&D/EMEA"}, id="path-separator"),
]


@pytest.fixture(scope="module")
def client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _rejected_fields(response):
    """The request fields the 422 answer names."""
    return [tuple(item["loc"]) for item in response.json()["detail"]]


@pytest.mark.parametrize("field", UNACCEPTABLE_NAMES)
def test_group_creation_rejects_an_unacceptable_name_before_the_service(client, field):
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.create_group") as mock_create, \
         patch(f"{API}.record_security_event") as audit:
        response = client.post(
            "/groups", json={"tenant_id": "tenant-a", **field}, headers=HEADERS
        )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert _rejected_fields(response) == [("body", "group_name")]
    mock_create.assert_not_called()
    audit.assert_not_called()


@pytest.mark.parametrize("field", UNACCEPTABLE_NAMES)
def test_group_rename_rejects_an_unacceptable_name_before_the_service(client, field):
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.update_group") as mock_update, \
         patch(f"{API}.record_security_event") as audit:
        response = client.put("/groups/7", json=field, headers=HEADERS)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert _rejected_fields(response) == [("body", "group_name")]
    mock_update.assert_not_called()
    audit.assert_not_called()


def test_group_creation_hands_the_trimmed_name_to_the_service(client):
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.create_group", return_value={"group_id": 12, "group_name": "Sales"}) as mock_create, \
         patch(f"{API}.record_security_event"):
        response = client.post(
            "/groups", json={"tenant_id": "tenant-a", "group_name": "  Sales  "}, headers=HEADERS
        )

    assert response.status_code == HTTPStatus.CREATED
    assert mock_create.call_args.kwargs["group_name"] == "Sales"


def test_group_rename_hands_the_trimmed_name_to_the_service(client):
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.update_group", return_value=True) as mock_update, \
         patch(f"{API}.record_security_event"):
        response = client.put("/groups/7", json={"group_name": "  Sales  "}, headers=HEADERS)

    assert response.status_code == HTTPStatus.OK
    assert mock_update.call_args.kwargs["updates"] == {"group_name": "Sales"}


def test_group_update_that_leaves_the_name_alone_still_reaches_the_service(client):
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.update_group", return_value=True) as mock_update, \
         patch(f"{API}.record_security_event"):
        response = client.put(
            "/groups/7", json={"group_description": "New text"}, headers=HEADERS
        )

    assert response.status_code == HTTPStatus.OK
    assert mock_update.call_args.kwargs["updates"] == {"group_description": "New text"}
