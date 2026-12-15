# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant scope of group membership writes: an ADMIN stays inside their own tenant, SU may cross it."""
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
from management.services.permission.identity.groups import (  # noqa: E402
    add_user_to_groups,
    add_user_to_single_group,
    remove_user_from_single_group,
    update_group_members,
)

SERVICE = "management.services.permission.identity.groups"
TENANT = "tenant-a"
FOREIGN_TENANT = "tenant-b"
MEMBER = "member-1"


def _row(group_id, tenant_id=TENANT):
    """Build an active group row in the shape query_groups returns."""
    return {
        "group_id": group_id,
        "tenant_id": tenant_id,
        "group_name": f"G{group_id}",
        "parent_group_id": None,
        "group_path": f"/{group_id}/",
    }


@pytest.fixture
def admin():
    return {"user_id": "admin-a", "tenant_id": TENANT, "user_role": "ADMIN"}


@pytest.fixture
def super_admin():
    return {"user_id": "su-1", "tenant_id": "platform", "user_role": "SU"}


@pytest.fixture
def ordinary_user():
    return {"user_id": "user-a", "tenant_id": TENANT, "user_role": "USER"}


def _in_tenant(member_tenant=TENANT):
    """Answer get_user_tenant_in_tenant only for the tenant the member really belongs to."""
    def _lookup(user_id, tenant_id):
        if user_id == MEMBER and tenant_id == member_tenant:
            return {"user_id": user_id, "tenant_id": tenant_id}
        return None

    return _lookup


# Each membership write paired with the DB function it must never reach for a
# foreign group, and the value that function returns on success.
MEMBER_WRITES = [
    pytest.param(lambda gid, uid: add_user_to_single_group(gid, MEMBER, uid),
                 "add_user_to_group", 128, id="add-one"),
    pytest.param(lambda gid, uid: update_group_members(gid, [MEMBER], uid),
                 "replace_group_members",
                 {"added_count": 1, "removed_count": 0}, id="replace-list"),
    pytest.param(lambda gid, uid: remove_user_from_single_group(gid, MEMBER, uid),
                 "remove_user_from_group", True, id="remove-one"),
]


@pytest.mark.parametrize("write, db_function, db_result", MEMBER_WRITES)
@patch(f"{SERVICE}.check_user_in_group", return_value=False)
@patch(f"{SERVICE}.get_user_tenant_in_tenant")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_admin_membership_write_on_a_foreign_group_is_rejected(
    mock_get_user, mock_query, mock_in_tenant, mock_check, admin, write, db_function, db_result
):
    """An ADMIN may not add, replace or remove members of another tenant's group."""
    mock_get_user.return_value = admin
    mock_query.return_value = _row(7, tenant_id=FOREIGN_TENANT)
    mock_in_tenant.side_effect = _in_tenant()

    with patch(f"{SERVICE}.{db_function}", return_value=db_result) as mock_db_write:
        with pytest.raises(NotFoundException) as exc_info:
            write(7, "admin-a")
        mock_db_write.assert_not_called()

    # The foreign tenant is never named, so the caller learns nothing about it,
    # and the answer is 404 rather than the 401 the frontend treats as sign-out.
    assert str(exc_info.value) == "Group 7 not found"


@pytest.mark.parametrize("write, db_function, db_result", MEMBER_WRITES)
@patch(f"{SERVICE}.check_user_in_group", return_value=False)
@patch(f"{SERVICE}.get_user_tenant_in_tenant")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_admin_membership_write_on_an_own_group_proceeds(
    mock_get_user, mock_query, mock_in_tenant, mock_check, admin, write, db_function, db_result
):
    """The tenant check is a boundary, not a blanket block: the caller's own group passes."""
    mock_get_user.return_value = admin
    mock_query.return_value = _row(7, tenant_id=TENANT)
    mock_in_tenant.side_effect = _in_tenant()

    with patch(f"{SERVICE}.{db_function}", return_value=db_result) as mock_db_write:
        write(7, "admin-a")

    mock_db_write.assert_called_once()


@pytest.mark.parametrize("write, db_function, db_result", MEMBER_WRITES)
@patch(f"{SERVICE}.check_user_in_group", return_value=False)
@patch(f"{SERVICE}.get_user_tenant_in_tenant")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_su_membership_write_reaches_a_foreign_group(
    mock_get_user, mock_query, mock_in_tenant, mock_check, super_admin, write, db_function, db_result
):
    """SU is the platform administrator and may act on the members of any tenant's group."""
    mock_get_user.return_value = super_admin
    mock_query.return_value = _row(7, tenant_id=FOREIGN_TENANT)
    mock_in_tenant.side_effect = _in_tenant(member_tenant=FOREIGN_TENANT)

    with patch(f"{SERVICE}.{db_function}", return_value=db_result) as mock_db_write:
        write(7, "su-1")

    mock_db_write.assert_called_once()


@pytest.mark.parametrize("write, db_function, db_result", MEMBER_WRITES)
@patch(f"{SERVICE}.check_user_in_group", return_value=False)
@patch(f"{SERVICE}.get_user_tenant_in_tenant")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_admin_without_a_tenant_cannot_write_any_membership(
    mock_get_user, mock_query, mock_in_tenant, mock_check, write, db_function, db_result
):
    """A caller record without a tenant matches no group, so the check fails closed."""
    mock_get_user.return_value = {"user_id": "admin-a", "tenant_id": None, "user_role": "ADMIN"}
    mock_query.return_value = _row(7, tenant_id=TENANT)
    mock_in_tenant.side_effect = _in_tenant()

    with patch(f"{SERVICE}.{db_function}", return_value=db_result) as mock_db_write:
        with pytest.raises(NotFoundException, match="Group 7 not found"):
            write(7, "admin-a")
        mock_db_write.assert_not_called()


# ──────────────────────────────────────────────────────────────────────────────
# The member must belong to the group's tenant, and must exist at all
# ──────────────────────────────────────────────────────────────────────────────

@patch(f"{SERVICE}.add_user_to_group")
@patch(f"{SERVICE}.check_user_in_group", return_value=False)
@patch(f"{SERVICE}.get_user_tenant_in_tenant")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_adding_a_member_of_another_tenant_is_rejected(
    mock_get_user, mock_query, mock_in_tenant, mock_check, mock_add, admin
):
    """A foreign user must not be pulled into the caller's own group."""
    mock_get_user.return_value = admin
    mock_query.return_value = _row(7, tenant_id=TENANT)
    mock_in_tenant.side_effect = _in_tenant(member_tenant=FOREIGN_TENANT)

    with pytest.raises(ValidationError, match=f"User {MEMBER} does not belong to tenant {TENANT}"):
        add_user_to_single_group(7, MEMBER, "admin-a")

    mock_add.assert_not_called()


@patch(f"{SERVICE}.add_user_to_group")
@patch(f"{SERVICE}.check_user_in_group", return_value=False)
@patch(f"{SERVICE}.get_user_tenant_in_tenant", return_value=None)
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_adding_an_unknown_user_is_rejected(
    mock_get_user, mock_query, mock_in_tenant, mock_check, mock_add, admin
):
    """An ID with no active tenant relationship must not become an orphan membership."""
    mock_get_user.return_value = admin
    mock_query.return_value = _row(7, tenant_id=TENANT)

    with pytest.raises(ValidationError, match=f"User {MEMBER} does not belong to tenant {TENANT}"):
        add_user_to_single_group(7, MEMBER, "admin-a")

    mock_add.assert_not_called()


@patch(f"{SERVICE}.replace_group_members")
@patch(f"{SERVICE}.get_user_tenant_in_tenant")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_replacing_members_refuses_the_whole_list_when_one_member_is_foreign(
    mock_get_user, mock_query, mock_in_tenant, mock_replace, admin
):
    """A refused list changes nothing: the valid member is not written either."""
    mock_get_user.return_value = admin
    mock_query.return_value = _row(7, tenant_id=TENANT)
    mock_in_tenant.side_effect = _in_tenant()

    with pytest.raises(ValidationError, match="User member-2 does not belong to tenant"):
        update_group_members(7, [MEMBER, "member-2"], "admin-a")

    mock_replace.assert_not_called()


@patch(f"{SERVICE}.replace_group_members")
@patch(f"{SERVICE}.get_user_tenant_in_tenant")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_replacing_members_with_an_empty_list_needs_no_member_lookup(
    mock_get_user, mock_query, mock_in_tenant, mock_replace, admin
):
    """Clearing a group stays possible: there is no member to validate."""
    mock_get_user.return_value = admin
    mock_query.return_value = _row(7, tenant_id=TENANT)
    mock_replace.return_value = {"added_count": 0, "removed_count": 3}

    result = update_group_members(7, [], "admin-a")

    assert result["removed_count"] == 3
    mock_in_tenant.assert_not_called()
    mock_replace.assert_called_once()


# ──────────────────────────────────────────────────────────────────────────────
# Role gate: every membership write requires a group management role
# ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("write, db_function, db_result", MEMBER_WRITES)
@patch(f"{SERVICE}.check_user_in_group", return_value=False)
@patch(f"{SERVICE}.get_user_tenant_in_tenant")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_ordinary_user_cannot_write_memberships(
    mock_get_user, mock_query, mock_in_tenant, mock_check, ordinary_user,
    write, db_function, db_result
):
    """A plain USER holds no group management role, so no membership write is allowed."""
    mock_get_user.return_value = ordinary_user
    mock_query.return_value = _row(7, tenant_id=TENANT)
    mock_in_tenant.side_effect = _in_tenant()

    with patch(f"{SERVICE}.{db_function}", return_value=db_result) as mock_db_write:
        with pytest.raises(UnauthorizedError, match="not authorized"):
            write(7, "user-a")
        mock_db_write.assert_not_called()


@patch(f"{SERVICE}.add_user_to_group")
@patch(f"{SERVICE}.check_user_in_group", return_value=True)
@patch(f"{SERVICE}.get_user_tenant_in_tenant")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_an_existing_member_is_reported_without_a_second_write(
    mock_get_user, mock_query, mock_in_tenant, mock_check, mock_add, admin
):
    """The idempotent answer is preserved, but only after the tenant and role checks."""
    mock_get_user.return_value = admin
    mock_query.return_value = _row(7, tenant_id=TENANT)
    mock_in_tenant.side_effect = _in_tenant()

    result = add_user_to_single_group(7, MEMBER, "admin-a")

    assert result == {"group_id": 7, "user_id": MEMBER, "already_member": True}
    mock_add.assert_not_called()


# ──────────────────────────────────────────────────────────────────────────────
# The batch entry point inherits the same boundary per group
# ──────────────────────────────────────────────────────────────────────────────

@patch(f"{SERVICE}.add_user_to_group")
@patch(f"{SERVICE}.check_user_in_group", return_value=False)
@patch(f"{SERVICE}.get_user_tenant_in_tenant")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_batch_addition_reports_a_foreign_group_as_failed_and_writes_nothing(
    mock_get_user, mock_query, mock_in_tenant, mock_check, mock_add, admin
):
    """One foreign group in the selection fails on its own; the own group still succeeds."""
    mock_get_user.return_value = admin
    mock_query.side_effect = lambda gid: _row(gid, tenant_id=FOREIGN_TENANT if gid == 6 else TENANT)
    mock_in_tenant.side_effect = _in_tenant()
    mock_add.return_value = 128

    results = add_user_to_groups(MEMBER, [5, 6], "admin-a")

    assert results[0]["group_id"] == 5
    assert results[0]["already_member"] is False
    assert results[1]["group_id"] == 6
    assert results[1]["error"] == "Group 6 not found"
    mock_add.assert_called_once()