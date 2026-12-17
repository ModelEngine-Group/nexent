# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Deletion-impact preview: authorization parity with the cascade delete and name resolution."""
import importlib.machinery
import sys
import types
from unittest.mock import MagicMock, patch

import pytest

# Mock external dependencies before importing
sys.modules['psycopg2'] = MagicMock()
boto3_module = types.ModuleType("boto3")
boto3_module.client = MagicMock()
boto3_module.resource = MagicMock()
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
sys.modules['boto3'] = boto3_module

# Patch storage factory and MinIO config validation to avoid errors during initialization
storage_client_mock = MagicMock()
minio_client_mock = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config',
      return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate',
      lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient',
      return_value=minio_client_mock).start()

from contracts.errors.exceptions import NotFoundException, UnauthorizedError, ValidationError  # noqa: E402
from management.services.permission.identity.groups import preview_groups_deletion  # noqa: E402

SERVICE = "management.services.permission.identity.groups"
DISPLAY = "management.services.permission.identity.display"
TENANT = "tenant-a"


@pytest.fixture
def admin():
    return {"user_id": "admin-a", "tenant_id": TENANT, "user_role": "ADMIN"}


def _db_preview(**overrides):
    """The DB-layer preview shape, including the raw member sample."""
    return {
        "selected_count": 1,
        "descendant_count": 2,
        "member_binding_count": 6,
        "group_ids": [5, 6, 7],
        "group_names": ["G1"],
        "descendant_names": ["G2", "G3"],
        "member_sample": [
            {"user_id": "u1", "username": "u1@example.com"},
            {"user_id": "u2", "username": "u2@example.com"},
            {"user_id": "u3", "username": ""},
        ],
        **overrides,
    }


def _own_row(group_id=5):
    return {"group_id": group_id, "tenant_id": TENANT, "group_name": f"G{group_id}"}


@patch(f"{DISPLAY}.get_cas_identities")
@patch(f"{SERVICE}.preview_group_subtree_deletion")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_preview_passes_counts_through_and_resolves_display_names(
        mock_get_user, mock_query, mock_preview, mock_cas, admin):
    """Counts and group names are the DB's; member names follow get_group_users' rule."""
    mock_get_user.return_value = admin
    mock_query.return_value = [_own_row()]
    mock_preview.return_value = _db_preview()
    mock_cas.return_value = {"u1": {"cas_username": "Zhang Wei", "email": "u1@example.com"}}

    result = preview_groups_deletion([5], "admin-a")

    assert result == {
        "selected_count": 1,
        "descendant_count": 2,
        "member_binding_count": 6,
        "group_ids": [5, 6, 7],
        "group_names": ["G1"],
        "descendant_names": ["G2", "G3"],
        # CAS name wins, then the account email, then the user ID.
        "member_names": ["Zhang Wei", "u2@example.com", "u3"],
    }
    mock_preview.assert_called_once_with(group_ids=[5])
    mock_query.assert_called_once_with([5])


@patch(f"{DISPLAY}.get_cas_identities")
@patch(f"{SERVICE}.preview_group_subtree_deletion")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_preview_survives_a_failing_cas_lookup(
        mock_get_user, mock_query, mock_preview, mock_cas, admin):
    """Optional display metadata never breaks the preview; emails remain."""
    mock_get_user.return_value = admin
    mock_query.return_value = [_own_row()]
    mock_preview.return_value = _db_preview()
    mock_cas.side_effect = RuntimeError("identity store down")

    result = preview_groups_deletion([5], "admin-a")

    assert result["member_names"] == ["u1@example.com", "u2@example.com", "u3"]
    assert result["member_binding_count"] == 6


@patch(f"{SERVICE}.preview_group_subtree_deletion")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_preview_requires_a_group_manage_role(mock_get_user, mock_preview):
    """A plain member may not read the deletion impact, exactly like the delete."""
    mock_get_user.return_value = {"user_id": "u1", "tenant_id": TENANT, "user_role": "USER"}

    with pytest.raises(UnauthorizedError, match="not authorized to preview group deletion"):
        preview_groups_deletion([5], "u1")

    mock_preview.assert_not_called()


@patch(f"{SERVICE}.preview_group_subtree_deletion")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_preview_unknown_user_is_not_found(mock_get_user, mock_preview):
    mock_get_user.return_value = None

    with pytest.raises(NotFoundException, match="User ghost not found"):
        preview_groups_deletion([5], "ghost")

    mock_preview.assert_not_called()


@patch(f"{SERVICE}.preview_group_subtree_deletion")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_preview_foreign_group_is_not_found(mock_get_user, mock_query, mock_preview, admin):
    """A foreign group is refused as not found before any subtree is read."""
    mock_get_user.return_value = admin
    mock_query.return_value = [{"group_id": 5, "tenant_id": "tenant-b", "group_name": "G5"}]

    with pytest.raises(NotFoundException, match="Group 5 not found"):
        preview_groups_deletion([5], "admin-a")

    mock_preview.assert_not_called()


@patch(f"{SERVICE}.preview_group_subtree_deletion")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_preview_missing_group_is_not_found(mock_get_user, mock_query, mock_preview, admin):
    mock_get_user.return_value = admin
    mock_query.return_value = []

    with pytest.raises(NotFoundException, match="Group 5 not found"):
        preview_groups_deletion([5], "admin-a")

    mock_preview.assert_not_called()


@patch(f"{DISPLAY}.get_cas_identities")
@patch(f"{SERVICE}.preview_group_subtree_deletion")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_preview_su_may_span_tenants(mock_get_user, mock_query, mock_preview, mock_cas):
    """SU bypasses the tenant restriction, like the batch delete does."""
    mock_get_user.return_value = {"user_id": "su", "tenant_id": "platform", "user_role": "SU"}
    mock_preview.return_value = _db_preview(member_sample=[])
    mock_cas.return_value = {}

    result = preview_groups_deletion([5], "su")

    assert result["member_names"] == []
    mock_query.assert_not_called()
    mock_preview.assert_called_once_with(group_ids=[5])


@patch(f"{SERVICE}.preview_group_subtree_deletion")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_preview_empty_selection_is_a_validation_error(mock_get_user, mock_preview):
    with pytest.raises(ValidationError, match="group_ids is required for deletion preview"):
        preview_groups_deletion([], "admin-a")

    mock_get_user.assert_not_called()
    mock_preview.assert_not_called()