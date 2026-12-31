# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Deletion-impact preview endpoint: pass-through, error mapping and request validation."""

import importlib.machinery
import os
import sys
import types
from http import HTTPStatus
from unittest.mock import MagicMock, patch

import pytest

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
patch('elasticsearch.Elasticsearch', return_value=MagicMock()).start()

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from contracts.errors.exceptions import NotFoundException, UnauthorizedError, ValidationError  # noqa: E402
from management.api.identity.group import router  # noqa: E402

app = FastAPI()
app.include_router(router)
client = TestClient(app)

API = "management.api.identity.group"
PREVIEW = {
    "selected_count": 1,
    "descendant_count": 2,
    "member_binding_count": 6,
    "group_ids": [5, 6, 7],
    "group_names": ["G1"],
    "descendant_names": ["G2", "G3"],
    "member_names": ["Zhang Wei", "Li Na"],
}


def test_preview_returns_the_service_impact():
    with patch(f"{API}.get_current_user_id") as mock_get_user, \
         patch(f"{API}.preview_groups_deletion") as mock_preview:
        mock_get_user.return_value = ("admin-a", "tenant-a")
        mock_preview.return_value = PREVIEW

        response = client.post(
            "/groups/delete-impact",
            json={"group_ids": [5]},
            headers={"Authorization": "Bearer token"},
        )

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body["message"] == "Group deletion impact retrieved successfully"
    assert body["data"] == PREVIEW
    mock_get_user.assert_called_once_with("Bearer token")
    mock_preview.assert_called_once_with(group_ids=[5], user_id="admin-a")


def test_preview_not_found_maps_to_404():
    with patch(f"{API}.get_current_user_id") as mock_get_user, \
         patch(f"{API}.preview_groups_deletion") as mock_preview:
        mock_get_user.return_value = ("admin-a", "tenant-a")
        mock_preview.side_effect = NotFoundException("Group 5 not found")

        response = client.post(
            "/groups/delete-impact",
            json={"group_ids": [5]},
            headers={"Authorization": "Bearer token"},
        )

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert "Group 5 not found" in response.json()["detail"]


def test_preview_validation_error_maps_to_400():
    with patch(f"{API}.get_current_user_id") as mock_get_user, \
         patch(f"{API}.preview_groups_deletion") as mock_preview:
        mock_get_user.return_value = ("admin-a", "tenant-a")
        mock_preview.side_effect = ValidationError("group_ids is required for deletion preview")

        response = client.post(
            "/groups/delete-impact",
            json={"group_ids": [5]},
            headers={"Authorization": "Bearer token"},
        )

    assert response.status_code == HTTPStatus.BAD_REQUEST


def test_preview_unauthorized_maps_to_401():
    with patch(f"{API}.get_current_user_id") as mock_get_user, \
         patch(f"{API}.preview_groups_deletion") as mock_preview:
        mock_get_user.return_value = ("u1", "tenant-a")
        mock_preview.side_effect = UnauthorizedError("User role ['USER'] not authorized")

        response = client.post(
            "/groups/delete-impact",
            json={"group_ids": [5]},
            headers={"Authorization": "Bearer token"},
        )

    assert response.status_code == HTTPStatus.UNAUTHORIZED


def test_preview_unexpected_error_maps_to_500():
    with patch(f"{API}.get_current_user_id") as mock_get_user, \
         patch(f"{API}.preview_groups_deletion") as mock_preview:
        mock_get_user.return_value = ("admin-a", "tenant-a")
        mock_preview.side_effect = RuntimeError("db down")

        response = client.post(
            "/groups/delete-impact",
            json={"group_ids": [5]},
            headers={"Authorization": "Bearer token"},
        )

    assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
    assert response.json()["detail"] == "Failed to preview group deletion"


@pytest.mark.parametrize("body", [{"group_ids": []}, {}, {"group_ids": "5"}])
def test_preview_rejects_an_invalid_selection(body):
    """The request model enforces a non-empty list of group IDs before any handler runs."""
    response = client.post(
        "/groups/delete-impact", json=body, headers={"Authorization": "Bearer token"}
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY