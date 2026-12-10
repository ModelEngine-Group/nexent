# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant scope of group writes: an ADMIN stays inside their own tenant, SU may cross it."""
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

from contracts.errors.exceptions import NotFoundException, ValidationError  # noqa: E402
from management.services.permission.identity.groups import (  # noqa: E402
    batch_delete_groups,
    batch_move_groups,
    delete_group,
    move_group,
    update_group,
)

SERVICE = "management.services.permission.identity.groups"
TENANT = "tenant-a"
FOREIGN_TENANT = "tenant-b"


def _rename(group_id, user_id):
    return update_group(group_id, {"group_name": "Renamed"}, user_id)


def _move_to_top_level(group_id, user_id):
    return move_group(group_id, None, user_id)


# Each single-group write paired with the DB function it must never reach for a
# foreign group, and the value that function returns on success.
SINGLE_WRITES = [
    pytest.param(_rename, "modify_group", True, id="update"),
    pytest.param(delete_group, "remove_empty_group",
                 {"deleted": True, "child_count": 0, "member_count": 0}, id="delete"),
    pytest.param(_move_to_top_level, "move_group_subtree", 1, id="move"),
]

ADMIN_RECORDS = [
    pytest.param({"user_id": "admin-a", "tenant_id": TENANT, "user_role": "ADMIN"},
                 id="single_role_column"),
    pytest.param({"user_id": "admin-a", "tenant_id": TENANT, "user_roles": ["ADMIN"]},
                 id="role_array"),
]


def _row(group_id, tenant_id=TENANT):
    """Build an active group row in the shape query_groups returns."""
    return {
        "group_id": group_id,
        "tenant_id": tenant_id,
        "group_name": f"G{group_id}",
        "parent_group_id": None,
        "group_path": f"/{group_id}/",
    }


def _lookup(*rows):
    """Answer query_groups for one ID (a dict) and for a list of IDs (a list)."""
    def _query(group_id):
        if isinstance(group_id, int):
            return next((row for row in rows if row["group_id"] == group_id), None)
        return [row for row in rows if row["group_id"] in group_id]

    return _query


@pytest.fixture
def admin():
    return {"user_id": "admin-a", "tenant_id": TENANT, "user_role": "ADMIN"}


@pytest.fixture
def super_admin():
    return {"user_id": "su-1", "tenant_id": "platform", "user_role": "SU"}


@pytest.mark.parametrize("write, db_function, db_result", SINGLE_WRITES)
@pytest.mark.parametrize("record", ADMIN_RECORDS)
@patch(f"{SERVICE}.check_sibling_name_exists", return_value=False)
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_admin_write_on_a_foreign_group_is_rejected(mock_get_user, mock_query, mock_sibling_check,
                                                    record, write, db_function, db_result):
    """An ADMIN may not rename, delete or move a group of another tenant."""
    mock_get_user.return_value = record
    mock_query.return_value = _row(7, tenant_id=FOREIGN_TENANT)

    with patch(f"{SERVICE}.{db_function}", return_value=db_result) as mock_db_write:
        with pytest.raises(NotFoundException) as exc_info:
            write(7, "admin-a")
        mock_db_write.assert_not_called()

    # The foreign tenant is never named, so the caller learns nothing about it,
    # and the answer is 404 rather than the 401 the frontend treats as sign-out.
    assert str(exc_info.value) == "Group 7 not found"


@pytest.mark.parametrize("write, db_function, db_result", SINGLE_WRITES)
@patch(f"{SERVICE}.check_sibling_name_exists", return_value=False)
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_admin_write_on_an_own_group_proceeds(mock_get_user, mock_query, mock_sibling_check,
                                              admin, write, db_function, db_result):
    """The tenant check is a boundary, not a blanket block: the caller's own group passes."""
    mock_get_user.return_value = admin
    mock_query.return_value = _row(7, tenant_id=TENANT)

    with patch(f"{SERVICE}.{db_function}", return_value=db_result) as mock_db_write:
        write(7, "admin-a")

    mock_db_write.assert_called_once()


@pytest.mark.parametrize("write, db_function, db_result", SINGLE_WRITES)
@patch(f"{SERVICE}.check_sibling_name_exists", return_value=False)
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_su_write_reaches_a_foreign_group(mock_get_user, mock_query, mock_sibling_check,
                                          super_admin, write, db_function, db_result):
    """SU is the platform administrator and may act on the group of any tenant."""
    mock_get_user.return_value = super_admin
    mock_query.return_value = _row(7, tenant_id=FOREIGN_TENANT)

    with patch(f"{SERVICE}.{db_function}", return_value=db_result) as mock_db_write:
        write(7, "su-1")

    mock_db_write.assert_called_once()


@pytest.mark.parametrize("write, db_function, db_result", SINGLE_WRITES)
@patch(f"{SERVICE}.check_sibling_name_exists", return_value=False)
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_admin_without_a_tenant_cannot_write_any_group(mock_get_user, mock_query, mock_sibling_check,
                                                       write, db_function, db_result):
    """A caller record without a tenant matches no group, so the check fails closed."""
    mock_get_user.return_value = {"user_id": "admin-a", "tenant_id": None, "user_role": "ADMIN"}
    mock_query.return_value = _row(7, tenant_id=TENANT)

    with patch(f"{SERVICE}.{db_function}", return_value=db_result) as mock_db_write:
        with pytest.raises(NotFoundException, match="Group 7 not found"):
            write(7, "admin-a")
        mock_db_write.assert_not_called()


@patch(f"{SERVICE}.remove_group_subtrees")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_admin_batch_delete_rejects_a_selection_with_a_foreign_group(mock_get_user, mock_query,
                                                                     mock_remove, admin):
    """One foreign ID rejects the whole selection before the cascade starts."""
    mock_get_user.return_value = admin
    mock_query.side_effect = _lookup(_row(5), _row(6, tenant_id=FOREIGN_TENANT))

    with pytest.raises(NotFoundException, match="Group 6 not found"):
        batch_delete_groups([5, 6], "admin-a")

    mock_remove.assert_not_called()


@patch(f"{SERVICE}.remove_group_subtrees")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_admin_batch_delete_rejects_a_selection_with_a_missing_group(mock_get_user, mock_query,
                                                                     mock_remove, admin):
    """A requested group that no longer exists is reported instead of being skipped."""
    mock_get_user.return_value = admin
    mock_query.side_effect = _lookup(_row(5))

    with pytest.raises(NotFoundException, match="Group 999 not found"):
        batch_delete_groups([5, 999], "admin-a")

    mock_remove.assert_not_called()


@patch(f"{SERVICE}.remove_group_subtrees")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_admin_batch_delete_accepts_a_selection_of_own_groups(mock_get_user, mock_query,
                                                              mock_remove, admin):
    mock_get_user.return_value = admin
    mock_query.side_effect = _lookup(_row(5), _row(6))
    mock_remove.return_value = {
        "deleted_group_ids": [5, 6], "deleted_count": 2, "unbound_member_count": 0,
    }

    result = batch_delete_groups([5, 6], "admin-a")

    assert result["requested_count"] == 2
    mock_remove.assert_called_once_with(group_ids=[5, 6], updated_by="admin-a")


@patch(f"{SERVICE}.remove_group_subtrees")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_su_batch_delete_cascades_across_tenants_without_a_tenant_lookup(
    mock_get_user, mock_query, mock_remove, super_admin
):
    """SU is not limited to a tenant, so the service does not look the groups up for it."""
    mock_get_user.return_value = super_admin
    mock_remove.return_value = {
        "deleted_group_ids": [7], "deleted_count": 1, "unbound_member_count": 0,
    }

    batch_delete_groups([7], "su-1")

    mock_query.assert_not_called()
    mock_remove.assert_called_once_with(group_ids=[7], updated_by="su-1")


@patch(f"{SERVICE}.move_group_subtree")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_admin_batch_move_rejects_a_foreign_group_before_anything_moves(
    mock_get_user, mock_query, mock_move, admin
):
    mock_get_user.return_value = admin
    mock_query.side_effect = _lookup(_row(5), _row(6, tenant_id=FOREIGN_TENANT), _row(9))

    with pytest.raises(NotFoundException, match="Group 6 not found"):
        batch_move_groups([5, 6], 9, "admin-a")

    mock_move.assert_not_called()


@patch(f"{SERVICE}.move_group_subtree")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_admin_batch_move_rejects_a_foreign_parent(mock_get_user, mock_query, mock_move, admin):
    """The destination must belong to the caller's tenant just like the moved groups."""
    mock_get_user.return_value = admin
    mock_query.side_effect = _lookup(_row(5), _row(9, tenant_id=FOREIGN_TENANT))

    with pytest.raises(NotFoundException) as exc_info:
        batch_move_groups([5], 9, "admin-a")

    assert str(exc_info.value) == "Parent group 9 not found"
    mock_move.assert_not_called()


@patch(f"{SERVICE}.move_group_subtree")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_admin_batch_move_rejects_a_missing_parent(mock_get_user, mock_query, mock_move, admin):
    mock_get_user.return_value = admin
    mock_query.side_effect = _lookup(_row(5))

    with pytest.raises(NotFoundException, match="Parent group 9 not found"):
        batch_move_groups([5], 9, "admin-a")

    mock_move.assert_not_called()


@patch(f"{SERVICE}.move_group_subtree")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_admin_batch_move_accepts_own_groups_under_an_own_parent(mock_get_user, mock_query,
                                                                 mock_move, admin):
    mock_get_user.return_value = admin
    mock_query.side_effect = _lookup(_row(5), _row(6), _row(9))
    mock_move.return_value = 1

    result = batch_move_groups([5, 6], 9, "admin-a")

    assert result == {
        "moved": [{"group_id": 5, "updated_count": 1}, {"group_id": 6, "updated_count": 1}],
        "failed": [],
        "moved_count": 2,
        "failed_count": 0,
    }


@patch(f"{SERVICE}.move_group_subtree")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_su_batch_move_crosses_tenants_without_a_tenant_lookup(mock_get_user, mock_query,
                                                               mock_move, super_admin):
    """SU is not limited to a tenant: only the selection itself is looked up."""
    mock_get_user.return_value = super_admin
    mock_query.side_effect = _lookup(_row(7, tenant_id=FOREIGN_TENANT))
    mock_move.return_value = 1

    result = batch_move_groups([7], 9, "su-1")

    assert result["moved_count"] == 1
    mock_query.assert_called_once_with([7])
    mock_move.assert_called_once_with(group_id=7, new_parent_id=9, updated_by="su-1")


# ──────────────────────────────────────────────────────────────────────────────
# Rejections reported by the delete that checks inside the tenant lock
# ──────────────────────────────────────────────────────────────────────────────

def _locked_delete(**outcome):
    """Outcome of remove_empty_group; a delete succeeds unless told otherwise."""
    return {"deleted": True, "child_count": 0, "member_count": 0, **outcome}


@patch(f"{SERVICE}.get_group_users")
@patch(f"{SERVICE}.remove_empty_group")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_delete_reports_children_found_inside_the_lock(mock_get_user, mock_query,
                                                       mock_remove_empty, mock_members, admin):
    """A child that appeared while the delete waited for the lock refuses the delete."""
    mock_get_user.return_value = admin
    mock_query.return_value = _row(5)
    mock_remove_empty.return_value = _locked_delete(deleted=False, child_count=1)

    with pytest.raises(ValidationError) as exc_info:
        delete_group(5, "admin-a")

    assert exc_info.value.payload == {
        "reason": "HAS_CHILDREN", "message": "Delete or move child groups first",
    }
    mock_members.assert_not_called()


@patch(f"{SERVICE}.get_group_users")
@patch(f"{SERVICE}.remove_empty_group")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_delete_member_without_a_display_name_is_listed_by_id(mock_get_user, mock_query,
                                                              mock_remove_empty, mock_members,
                                                              admin):
    mock_get_user.return_value = admin
    mock_query.return_value = _row(5)
    mock_remove_empty.return_value = _locked_delete(deleted=False, member_count=2)
    mock_members.return_value = [{"id": "u1", "username": ""}, {"id": "u2"}]

    with pytest.raises(ValidationError) as exc_info:
        delete_group(5, "admin-a")

    payload = exc_info.value.payload
    assert payload["reason"] == "HAS_MEMBERS"
    assert payload["member_count"] == 2
    assert payload["member_names"] == ["u1", "u2"]
    assert payload["message"] == "Group still has 2 members: u1, u2. Remove them first"


@patch(f"{SERVICE}.get_group_users")
@patch(f"{SERVICE}.remove_empty_group")
@patch(f"{SERVICE}.query_groups")
@patch(f"{SERVICE}.get_user_tenant_by_user_id")
def test_delete_group_removed_while_waiting_for_the_lock_is_not_found(mock_get_user, mock_query,
                                                                      mock_remove_empty, mock_members,
                                                                      admin):
    """The locked re-read reports a group deleted meanwhile; no rejection is invented."""
    mock_get_user.return_value = admin
    mock_query.return_value = _row(5)
    mock_remove_empty.side_effect = NotFoundException("Group 5 not found")

    with pytest.raises(NotFoundException, match="Group 5 not found"):
        delete_group(5, "admin-a")

    mock_members.assert_not_called()
