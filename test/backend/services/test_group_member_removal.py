# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Batch member removal: the selection alone decides what is removed, inside the caller's tenant."""
import importlib.machinery
import sys
import types
from types import SimpleNamespace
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

from contracts.errors.exceptions import (  # noqa: E402
    NotFoundException,
    UnauthorizedError,
    ValidationError,
)
from management.services.permission.identity.groups import remove_group_members  # noqa: E402

SERVICE = "management.services.permission.identity.groups"
TENANT = "tenant-a"
FOREIGN_TENANT = "tenant-b"
GROUP = 7


class _MembershipTable:
    """The active memberships of one group, kept the way the database layer keeps them.

    The writers follow the contract of their database functions and record
    every call, so a write the service was not expected to make shows up.
    """

    def __init__(self, *active_user_ids):
        self.active = set(active_user_ids)
        self.writes = []

    def remove_users(self, group_id, user_ids, updated_by):
        """remove_users_from_group: end the active memberships among the listed users."""
        self.writes.append(("remove", group_id, list(user_ids), updated_by))
        ended = self.active.intersection(user_ids)
        self.active.difference_update(ended)
        return len(ended)

    def add(self, group_id, user_id, created_by, db_session=None):
        """add_user_to_group: there is nothing to add on a removal."""
        self.writes.append(("add", group_id, user_id, created_by))
        self.active.add(user_id)
        return len(self.writes)


def _group(group_id, tenant_id=TENANT):
    """Build an active group row in the shape query_groups returns."""
    return {"group_id": group_id, "tenant_id": tenant_id, "group_path": f"/{group_id}/"}


@pytest.fixture
def admin():
    return {"user_id": "admin-a", "tenant_id": TENANT, "user_role": "ADMIN"}


@pytest.fixture
def super_admin():
    return {"user_id": "su-1", "tenant_id": "platform", "user_role": "SU"}


@pytest.fixture
def writers():
    """Every database writer the service could reach, plus the member list reader."""
    with patch(f"{SERVICE}.get_user_tenant_by_user_id") as mock_get_user, \
         patch(f"{SERVICE}.query_groups") as mock_query, \
         patch(f"{SERVICE}.remove_users_from_group") as mock_remove_users, \
         patch(f"{SERVICE}.get_group_users") as mock_members, \
         patch(f"{SERVICE}.remove_user_from_group") as mock_remove_one, \
         patch(f"{SERVICE}.add_user_to_group") as mock_add:
        mock_query.return_value = _group(GROUP)
        yield SimpleNamespace(
            get_user=mock_get_user, query=mock_query, remove_users=mock_remove_users,
            members=mock_members, remove_one=mock_remove_one, add=mock_add,
        )


def test_only_the_selected_members_leave_the_group(writers, admin):
    """A member added by someone else after the caller read the group is not named and stays."""
    table = _MembershipTable("a", "b", "late-joiner")
    writers.remove_users.side_effect = table.remove_users
    writers.get_user.return_value = admin

    result = remove_group_members(GROUP, ["a", "b"], "admin-a")

    assert table.active == {"late-joiner"}
    assert result == {"group_id": GROUP, "removed_count": 2, "requested_count": 2}
    # The selection is handed over as it is. The current member list is not
    # read to work out what to keep, which is where a snapshot would come in.
    writers.remove_users.assert_called_once_with(
        group_id=GROUP, user_ids=["a", "b"], updated_by="admin-a"
    )
    writers.members.assert_not_called()
    assert table.writes == [("remove", GROUP, ["a", "b"], "admin-a")]


def test_a_member_removed_by_someone_else_is_not_restored(writers, admin):
    """A selected member who already left is skipped, not put back into the group."""
    table = _MembershipTable("a")  # "gone" left before this request arrived
    writers.remove_users.side_effect = table.remove_users
    writers.get_user.return_value = admin

    result = remove_group_members(GROUP, ["a", "gone"], "admin-a")

    assert table.active == set()
    assert result["removed_count"] == 1
    assert result["requested_count"] == 2
    # One write for the whole selection, and it is a removal: nothing is added.
    assert table.writes == [("remove", GROUP, ["a", "gone"], "admin-a")]
    writers.add.assert_not_called()
    writers.remove_one.assert_not_called()


def test_a_user_named_twice_counts_as_one(writers, admin):
    writers.get_user.return_value = admin
    writers.remove_users.return_value = 1

    result = remove_group_members(GROUP, ["a", "a"], "admin-a")

    assert result == {"group_id": GROUP, "removed_count": 1, "requested_count": 1}


@pytest.mark.parametrize("record", [
    pytest.param({"user_id": "admin-a", "tenant_id": TENANT, "user_role": "ADMIN"},
                 id="single_role_column"),
    pytest.param({"user_id": "admin-a", "tenant_id": TENANT, "user_roles": ["ADMIN"]},
                 id="role_array"),
])
def test_admin_cannot_remove_members_from_a_group_of_another_tenant(writers, record):
    """An ADMIN may not change the members of a group that is not in their tenant."""
    writers.get_user.return_value = record
    writers.query.return_value = _group(GROUP, tenant_id=FOREIGN_TENANT)

    with pytest.raises(NotFoundException) as exc_info:
        remove_group_members(GROUP, ["a"], "admin-a")

    # The foreign tenant is never named, and the answer is 404 rather than
    # the 401 the frontend treats as sign-out.
    assert str(exc_info.value) == "Group 7 not found"
    writers.remove_users.assert_not_called()


def test_admin_removes_members_from_a_group_of_their_own_tenant(writers, admin):
    writers.get_user.return_value = admin
    writers.remove_users.return_value = 1

    remove_group_members(GROUP, ["a"], "admin-a")

    writers.remove_users.assert_called_once_with(group_id=GROUP, user_ids=["a"], updated_by="admin-a")


def test_admin_without_a_tenant_cannot_remove_members(writers):
    """A caller record without a tenant matches no group, so the check fails closed."""
    writers.get_user.return_value = {"user_id": "admin-a", "tenant_id": None, "user_role": "ADMIN"}

    with pytest.raises(NotFoundException, match="Group 7 not found"):
        remove_group_members(GROUP, ["a"], "admin-a")

    writers.remove_users.assert_not_called()


def test_su_removes_members_from_a_group_of_any_tenant(writers, super_admin):
    """SU is the platform administrator and may change the members of any group."""
    writers.get_user.return_value = super_admin
    writers.query.return_value = _group(GROUP, tenant_id=FOREIGN_TENANT)
    writers.remove_users.return_value = 1

    result = remove_group_members(GROUP, ["a"], "su-1")

    assert result["removed_count"] == 1
    writers.remove_users.assert_called_once_with(group_id=GROUP, user_ids=["a"], updated_by="su-1")


def test_a_user_without_a_management_role_cannot_remove_members(writers):
    writers.get_user.return_value = {"user_id": "user-1", "tenant_id": TENANT, "user_role": "USER"}

    with pytest.raises(UnauthorizedError, match="not authorized to manage group memberships"):
        remove_group_members(GROUP, ["a"], "user-1")

    writers.query.assert_not_called()
    writers.remove_users.assert_not_called()


@pytest.mark.parametrize("caller_exists, group_exists, message", [
    pytest.param(False, True, "User admin-a not found", id="caller-missing"),
    pytest.param(True, False, "Group 7 not found", id="group-missing"),
])
def test_a_missing_caller_or_group_is_reported_before_anything_is_written(
        writers, admin, caller_exists, group_exists, message):
    writers.get_user.return_value = admin if caller_exists else None
    writers.query.return_value = _group(GROUP) if group_exists else None

    with pytest.raises(NotFoundException, match=message):
        remove_group_members(GROUP, ["a"], "admin-a")

    writers.remove_users.assert_not_called()


def test_a_request_without_users_is_rejected_before_anything_is_read(writers):
    with pytest.raises(ValidationError, match="user_ids is required"):
        remove_group_members(GROUP, [], "admin-a")

    writers.get_user.assert_not_called()
    writers.remove_users.assert_not_called()
