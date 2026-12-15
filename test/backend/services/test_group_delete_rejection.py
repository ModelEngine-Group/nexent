# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Composite delete rejection: children and members are reported in one payload."""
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

from contracts.errors.exceptions import ValidationError  # noqa: E402
from management.services.permission.identity.groups import delete_group  # noqa: E402

SERVICE = "management.services.permission.identity.groups"
TENANT = "tenant-a"


@pytest.fixture
def admin():
    return {"user_id": "admin-a", "tenant_id": TENANT, "user_role": "ADMIN"}


def _row(group_id=5):
    """Build an active group row in the shape query_groups returns."""
    return {"group_id": group_id, "tenant_id": TENANT, "group_name": f"G{group_id}"}


def _locked_delete(**outcome):
    """Outcome of remove_empty_group; a delete succeeds unless told otherwise."""
    return {"deleted": True, "child_count": 0, "member_count": 0, **outcome}


def _rejection_payload(mock_get_user, mock_query, mock_remove_empty, admin, outcome):
    """Run delete_group against a locked rejection and return the error payload."""
    mock_get_user.return_value = admin
    mock_query.return_value = _row()
    mock_remove_empty.return_value = _locked_delete(deleted=False, **outcome)
    with pytest.raises(ValidationError) as exc_info:
        delete_group(5, "admin-a")
    return exc_info.value.payload


@patch(f"{SERVICE}.get_group_users")
@patch(f"{SERVICE}.remove_empty_group")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_children_and_members_are_both_reported(mock_get_user, mock_query,
                                                mock_remove_empty, mock_members, admin):
    """A group with children AND members reports both counts in one rejection."""
    mock_members.return_value = [
        {"id": "u1", "username": "Zhang Wei"},
        {"id": "u2", "username": "Li Na"},
        {"id": "u3", "username": "u3@example.com"},
    ]

    payload = _rejection_payload(
        mock_get_user, mock_query, mock_remove_empty, admin,
        {"child_count": 2, "member_count": 3},
    )

    # The primary reason keeps its historical rule so older clients keep working.
    assert payload["reason"] == "HAS_CHILDREN"
    assert payload["child_count"] == 2
    assert payload["member_count"] == 3
    assert payload["member_names"] == ["Zhang Wei", "Li Na", "u3@example.com"]
    # The message names both blockers instead of only the children.
    assert "2 child groups" in payload["message"]
    assert "3 members" in payload["message"]
    mock_members.assert_called_once_with(5)


@patch(f"{SERVICE}.get_group_users")
@patch(f"{SERVICE}.remove_empty_group")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_composite_rejection_caps_names_at_five(mock_get_user, mock_query,
                                                mock_remove_empty, mock_members, admin):
    mock_members.return_value = [{"id": f"u{i}", "username": f"Name {i}"} for i in range(7)]

    payload = _rejection_payload(
        mock_get_user, mock_query, mock_remove_empty, admin,
        {"child_count": 1, "member_count": 7},
    )

    assert payload["member_count"] == 7
    assert payload["member_names"] == [f"Name {i}" for i in range(5)]


@patch(f"{SERVICE}.get_group_users")
@patch(f"{SERVICE}.remove_empty_group")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_composite_rejection_lists_nameless_members_by_id(mock_get_user, mock_query,
                                                          mock_remove_empty, mock_members, admin):
    mock_members.return_value = [{"id": "u1", "username": ""}, {"id": "u2"}]

    payload = _rejection_payload(
        mock_get_user, mock_query, mock_remove_empty, admin,
        {"child_count": 1, "member_count": 2},
    )

    assert payload["member_names"] == ["u1", "u2"]


@patch(f"{SERVICE}.get_group_users")
@patch(f"{SERVICE}.remove_empty_group")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_children_only_keeps_the_legacy_shape(mock_get_user, mock_query,
                                              mock_remove_empty, mock_members, admin):
    """Without members the rejection keeps its historical message and empty names."""
    payload = _rejection_payload(
        mock_get_user, mock_query, mock_remove_empty, admin, {"child_count": 2},
    )

    assert payload["reason"] == "HAS_CHILDREN"
    assert payload["child_count"] == 2
    assert payload["member_count"] == 0
    assert payload["member_names"] == []
    assert payload["message"] == "Delete or move child groups first"
    # No members means no member lookup.
    mock_members.assert_not_called()


@patch(f"{SERVICE}.get_group_users")
@patch(f"{SERVICE}.remove_empty_group")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_members_only_keeps_the_legacy_shape(mock_get_user, mock_query,
                                             mock_remove_empty, mock_members, admin):
    mock_members.return_value = [{"id": "u1", "username": "Zhang Wei"}]

    payload = _rejection_payload(
        mock_get_user, mock_query, mock_remove_empty, admin, {"member_count": 1},
    )

    assert payload["reason"] == "HAS_MEMBERS"
    assert payload["child_count"] == 0
    assert payload["member_count"] == 1
    assert payload["member_names"] == ["Zhang Wei"]
    assert payload["message"] == "Group still has 1 members: Zhang Wei. Remove them first"