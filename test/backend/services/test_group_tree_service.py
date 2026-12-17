# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for the group hierarchy: pure path helpers, tree, create/move/delete rules."""
import importlib.machinery
import sys
import types
from contextlib import contextmanager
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

from contracts.errors.exceptions import (
    ForbiddenError,
    NotFoundException,
    TenantResourceLimitError,
    UnauthorizedError,
    ValidationError,
)
from management.services.permission.identity.group_tree import (
    MAX_GROUP_LEVEL,
    is_descendant,
    path_ids,
    path_level,
    subtree_max_depth,
)
from management.services.permission.identity.groups import (
    create_group,
    delete_group,
    get_group_tree,
    move_group,
    update_group,
)

SERVICE = 'management.services.permission.identity.groups'


@pytest.fixture
def admin_user():
    """Mock an ADMIN user tenant record."""
    return {"user_id": "admin-1", "tenant_id": "t1", "user_role": "ADMIN"}


@pytest.fixture
def fake_sessions():
    """Capture sessions opened by the service and mirror get_db_session semantics."""
    sessions = []

    @contextmanager
    def _ctx(db_session=None):
        session = MagicMock()
        sessions.append(session)
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    with patch(f'{SERVICE}.get_db_session', side_effect=_ctx):
        yield sessions


# ──────────────────────────────────────────────────────────────────────────────
# Pure path helpers
# ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path, expected", [
    ("/1/5/12/", [1, 5, 12]),
    ("/1/", [1]),
    ("/", []),
    ("", []),
    (None, []),
])
def test_path_ids(path, expected):
    assert path_ids(path) == expected


@pytest.mark.parametrize("path, level", [
    ("/1/5/12/", 3),
    ("/1/", 1),
    ("/", 0),
    ("", 0),
    (None, 0),
])
def test_path_level(path, level):
    assert path_level(path) == level


@pytest.mark.parametrize("candidate, ancestor, expected", [
    ("/1/5/12/", "/1/5/", True),     # proper descendant
    ("/1/5/", "/1/5/", True),        # self counts for move rejection
    ("/1/50/", "/1/5/", False),      # prefix must not match partial IDs
    ("/1/5/", "/1/5/12/", False),    # ancestor is not a descendant
    ("/2/5/", "/1/", False),
    ("", "/1/", False),
    ("/1/", "", False),
])
def test_is_descendant(candidate, ancestor, expected):
    assert is_descendant(candidate, ancestor) is expected


def test_subtree_max_depth_dict_rows():
    rows = [{"group_path": "/1/5/"}, {"group_path": "/1/5/12/"}, {"group_path": "/1/5/12/13/"}]
    assert subtree_max_depth(rows) == 4


def test_subtree_max_depth_orm_rows():
    rows = [SimpleNamespace(group_path="/1/"), SimpleNamespace(group_path="/1/5/")]
    assert subtree_max_depth(rows) == 2


def test_subtree_max_depth_empty_and_missing_paths():
    assert subtree_max_depth([]) == 0
    assert subtree_max_depth([{"group_path": None}, {}]) == 0


def test_max_group_level_is_five():
    assert MAX_GROUP_LEVEL == 5


# ──────────────────────────────────────────────────────────────────────────────
# Tree service
# ──────────────────────────────────────────────────────────────────────────────

@patch(f'{SERVICE}.count_subtree_users_by_tenant')
@patch(f'{SERVICE}.count_users_by_group_ids')
@patch(f'{SERVICE}.query_group_tree')
def test_get_group_tree_flat_rows_with_counts(mock_query_tree, mock_counts, mock_subtree_counts):
    mock_query_tree.return_value = [
        {"group_id": 1, "group_name": "Root", "group_description": None,
         "parent_group_id": None, "group_path": "/1/"},
        {"group_id": 5, "group_name": "Child", "group_description": "d",
         "parent_group_id": 1, "group_path": "/1/5/"},
    ]
    mock_counts.return_value = {1: 2}
    mock_subtree_counts.return_value = {1: 5}

    result = get_group_tree("t1")

    assert len(result) == 2
    assert result[0] == {"group_id": 1, "group_name": "Root", "group_description": None,
                         "parent_group_id": None, "group_path": "/1/", "user_count": 2,
                         "subtree_user_count": 5}
    assert result[1]["parent_group_id"] == 1
    assert result[1]["group_path"] == "/1/5/"
    assert result[1]["user_count"] == 0
    # A group absent from the subtree roll-up (no members anywhere below it)
    # defaults to 0 rather than being omitted from the contract.
    assert result[1]["subtree_user_count"] == 0
    mock_query_tree.assert_called_once_with("t1")
    mock_counts.assert_called_once_with([1, 5])
    mock_subtree_counts.assert_called_once_with("t1")


@patch(f'{SERVICE}.count_subtree_users_by_tenant')
@patch(f'{SERVICE}.count_users_by_group_ids')
@patch(f'{SERVICE}.query_group_tree')
def test_get_group_tree_empty(mock_query_tree, mock_counts, mock_subtree_counts):
    mock_query_tree.return_value = []
    assert get_group_tree("t1") == []
    mock_counts.assert_not_called()
    mock_subtree_counts.assert_not_called()


# ──────────────────────────────────────────────────────────────────────────────
# Create with parent and initial members
# ──────────────────────────────────────────────────────────────────────────────

@patch(f'{SERVICE}.query_groups')
@patch(f'{SERVICE}.add_user_to_group')
@patch(f'{SERVICE}.add_group')
@patch(f'{SERVICE}.get_user_tenant_in_tenant')
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_create_group_with_parent_and_members_one_session(
    mock_get_user, mock_in_tenant, mock_add_group, mock_add_member, mock_query_groups,
    admin_user, fake_sessions
):
    """Group creation and member binding share one session; response carries hierarchy fields."""
    mock_get_user.return_value = admin_user
    mock_in_tenant.return_value = {"user_id": "u1", "tenant_id": "t1"}
    mock_add_group.return_value = 12
    mock_add_member.side_effect = [101, 102]
    mock_query_groups.return_value = {"group_id": 12, "parent_group_id": 5, "group_path": "/1/5/12/"}

    result = create_group(
        tenant_id="t1", group_name="Child", user_id="admin-1",
        parent_group_id=5, user_ids=["u1", "u2"],
    )

    assert result["group_id"] == 12
    assert result["parent_group_id"] == 5
    assert result["group_path"] == "/1/5/12/"
    session = fake_sessions[0]
    mock_add_group.assert_called_once_with(
        tenant_id="t1", group_name="Child", group_description=None,
        created_by="admin-1", parent_group_id=5, db_session=session,
    )
    assert mock_add_member.call_count == 2
    for call in mock_add_member.call_args_list:
        assert call.kwargs["db_session"] is session
    session.commit.assert_called_once()
    session.rollback.assert_not_called()


@patch(f'{SERVICE}.query_groups')
@patch(f'{SERVICE}.add_user_to_group')
@patch(f'{SERVICE}.add_group')
@patch(f'{SERVICE}.get_user_tenant_in_tenant')
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_create_group_member_failure_rolls_back(
    mock_get_user, mock_in_tenant, mock_add_group, mock_add_member, mock_query_groups,
    admin_user, fake_sessions
):
    """A failing member insert rolls back the whole creation transaction."""
    mock_get_user.return_value = admin_user
    mock_in_tenant.return_value = {"user_id": "u1", "tenant_id": "t1"}
    mock_add_group.return_value = 12
    mock_add_member.side_effect = [101, Exception("insert failed")]

    with pytest.raises(Exception, match="insert failed"):
        create_group(tenant_id="t1", group_name="Child", user_id="admin-1", user_ids=["u1", "u2"])

    session = fake_sessions[0]
    session.rollback.assert_called_once()
    session.commit.assert_not_called()
    mock_query_groups.assert_not_called()


@patch(f'{SERVICE}.add_group')
@patch(f'{SERVICE}.get_user_tenant_in_tenant')
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_create_group_cross_tenant_member_rejected_before_write(
    mock_get_user, mock_in_tenant, mock_add_group, admin_user, fake_sessions
):
    """A member outside the tenant aborts creation before any write session opens."""
    mock_get_user.return_value = admin_user
    mock_in_tenant.side_effect = [{"user_id": "u1", "tenant_id": "t1"}, None]

    with pytest.raises(ValidationError, match="User u2 does not belong to tenant t1"):
        create_group(tenant_id="t1", group_name="Child", user_id="admin-1", user_ids=["u1", "u2"])

    mock_add_group.assert_not_called()
    assert fake_sessions == []


@pytest.mark.parametrize("error, match", [
    (NotFoundException("Parent group 99 not found"), "Parent group 99 not found"),
    (ValidationError("Parent group 5 does not belong to tenant t1"), "does not belong to tenant"),
    (ValidationError("Group name 'Child' already exists under this parent"), "already exists under this parent"),
    (ValidationError("Group hierarchy cannot exceed 5 levels"), "cannot exceed 5 levels"),
    (TenantResourceLimitError("Tenant group limit reached: maximum 1000 groups per tenant"), "group limit"),
])
@patch(f'{SERVICE}.add_group')
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_create_group_hierarchy_rejections_propagate(mock_get_user, mock_add_group, admin_user, fake_sessions, error, match):
    """Each lock-internal rejection surfaces unchanged and rolls the transaction back."""
    mock_get_user.return_value = admin_user
    mock_add_group.side_effect = error

    with pytest.raises(type(error), match=match):
        create_group(tenant_id="t1", group_name="Child", user_id="admin-1", parent_group_id=5)

    fake_sessions[0].rollback.assert_called_once()


# ──────────────────────────────────────────────────────────────────────────────
# Rename: the sibling check belongs to modify_group, inside the tenant lock
# ──────────────────────────────────────────────────────────────────────────────

@patch(f'{SERVICE}.modify_group')
@patch(f'{SERVICE}.query_groups')
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_update_group_same_parent_duplicate_rejected(mock_get_user, mock_query, mock_modify, admin_user):
    """The rejection comes from the locked check in modify_group and reaches the caller unchanged."""
    mock_get_user.return_value = admin_user
    mock_query.return_value = {"group_id": 12, "tenant_id": "t1", "parent_group_id": 5}
    mock_modify.side_effect = ValidationError("Group name 'Dup' already exists under this parent")

    with pytest.raises(ValidationError, match="already exists under this parent"):
        update_group(12, {"group_name": "Dup"}, "admin-1")

    mock_modify.assert_called_once_with(group_id=12, updates={"group_name": "Dup"}, updated_by="admin-1")


@patch(f'{SERVICE}.modify_group')
@patch(f'{SERVICE}.query_groups')
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_update_group_name_under_different_parent_allowed(mock_get_user, mock_query, mock_modify, admin_user):
    """A name that no sibling under the group's own parent uses is written."""
    mock_get_user.return_value = admin_user
    mock_query.return_value = {"group_id": 12, "tenant_id": "t1", "parent_group_id": 5}
    mock_modify.return_value = True

    assert update_group(12, {"group_name": "Nursing"}, "admin-1") is True
    mock_modify.assert_called_once_with(group_id=12, updates={"group_name": "Nursing"}, updated_by="admin-1")


# ──────────────────────────────────────────────────────────────────────────────
# Move
# ──────────────────────────────────────────────────────────────────────────────

def _tenant_group(group_id, group_path, tenant_id="t1"):
    """Build a group row of the mocked caller's tenant."""
    return {"group_id": group_id, "group_path": group_path, "tenant_id": tenant_id}


@patch(f'{SERVICE}.query_groups')
@patch(f'{SERVICE}.move_group_subtree')
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_move_group_success(mock_get_user, mock_move, mock_query, admin_user):
    mock_get_user.return_value = admin_user
    mock_move.return_value = 3
    mock_query.return_value = _tenant_group(5, "/2/5/")

    result = move_group(5, 2, "admin-1")

    assert result == {"group_id": 5, "parent_group_id": 2, "group_path": "/2/5/", "updated_count": 3}
    mock_move.assert_called_once_with(group_id=5, new_parent_id=2, updated_by="admin-1")


@patch(f'{SERVICE}.query_groups')
@patch(f'{SERVICE}.move_group_subtree')
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_move_group_to_top_level(mock_get_user, mock_move, mock_query, admin_user):
    mock_get_user.return_value = admin_user
    mock_move.return_value = 1
    mock_query.return_value = _tenant_group(5, "/5/")

    result = move_group(5, None, "admin-1")

    assert result["parent_group_id"] is None
    mock_move.assert_called_once_with(group_id=5, new_parent_id=None, updated_by="admin-1")


@patch(f'{SERVICE}.move_group_subtree')
@patch(f'{SERVICE}.query_groups')
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_move_group_group_not_found(mock_get_user, mock_query, mock_move, admin_user):
    """A missing group is rejected before the hierarchy code runs."""
    mock_get_user.return_value = admin_user
    mock_query.return_value = None

    with pytest.raises(NotFoundException, match="Group 5 not found"):
        move_group(5, 2, "admin-1")

    mock_move.assert_not_called()


@patch(f'{SERVICE}.move_group_subtree')
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_move_group_operator_not_found(mock_get_user, mock_move):
    """An unknown operator is rejected before any hierarchy lookup or write."""
    mock_get_user.return_value = None

    with pytest.raises(NotFoundException, match="User admin-1 not found"):
        move_group(5, 2, "admin-1")

    mock_move.assert_not_called()


@pytest.mark.parametrize("error, match", [
    (NotFoundException("Parent group 99 not found"), "Parent group 99 not found"),
    (ValidationError("Cannot move a group under itself or its descendants"), "under itself or its descendants"),
    (ValidationError("Group name 'G' already exists under this parent"), "already exists under this parent"),
    (ValidationError("Move would exceed the 5-level limit"), "exceed the 5-level limit"),
])
@patch(f'{SERVICE}.query_groups')
@patch(f'{SERVICE}.move_group_subtree')
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_move_group_rejections_propagate(mock_get_user, mock_move, mock_query, admin_user, error, match):
    mock_get_user.return_value = admin_user
    mock_query.return_value = _tenant_group(5, "/5/")
    mock_move.side_effect = error

    with pytest.raises(type(error), match=match):
        move_group(5, 2, "admin-1")


# ──────────────────────────────────────────────────────────────────────────────
# Delete checks
# ──────────────────────────────────────────────────────────────────────────────

def _locked_delete(**outcome):
    """Outcome of remove_empty_group; a delete succeeds unless told otherwise."""
    return {"deleted": True, "child_count": 0, "member_count": 0, **outcome}


@patch(f'{SERVICE}.remove_empty_group')
@patch(f'{SERVICE}.query_groups')
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_delete_group_with_children_rejected(mock_get_user, mock_query, mock_remove_empty, admin_user):
    mock_get_user.return_value = admin_user
    mock_query.return_value = {"group_id": 5, "tenant_id": "t1"}
    mock_remove_empty.return_value = _locked_delete(deleted=False, child_count=2)

    with pytest.raises(ValidationError) as exc_info:
        delete_group(5, "admin-1")

    assert exc_info.value.payload == {
        "reason": "HAS_CHILDREN",
        "child_count": 2,
        "member_count": 0,
        "member_names": [],
        "message": "Delete or move child groups first",
    }
    mock_remove_empty.assert_called_once_with(group_id=5, updated_by="admin-1")


@patch(f'{SERVICE}.get_group_users')
@patch(f'{SERVICE}.remove_empty_group')
@patch(f'{SERVICE}.query_groups')
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_delete_group_with_members_rejected(mock_get_user, mock_query, mock_remove_empty, mock_members, admin_user):
    mock_get_user.return_value = admin_user
    mock_query.return_value = {"group_id": 5, "tenant_id": "t1"}
    mock_remove_empty.return_value = _locked_delete(deleted=False, member_count=3)
    mock_members.return_value = [
        {"id": "u1", "username": "Zhang Wei"},
        {"id": "u2", "username": "Li Na"},
        {"id": "u3", "username": "u3@example.com"},
    ]

    with pytest.raises(ValidationError) as exc_info:
        delete_group(5, "admin-1")

    payload = exc_info.value.payload
    assert payload["reason"] == "HAS_MEMBERS"
    # The count is the one taken inside the lock, not the length of the name list.
    assert payload["member_count"] == 3
    assert payload["member_names"] == ["Zhang Wei", "Li Na", "u3@example.com"]
    assert "Group still has 3 members" in payload["message"]
    mock_members.assert_called_once_with(5)


@patch(f'{SERVICE}.get_group_users')
@patch(f'{SERVICE}.remove_empty_group')
@patch(f'{SERVICE}.query_groups')
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_delete_group_member_names_capped_at_five(mock_get_user, mock_query, mock_remove_empty, mock_members, admin_user):
    mock_get_user.return_value = admin_user
    mock_query.return_value = {"group_id": 5, "tenant_id": "t1"}
    mock_remove_empty.return_value = _locked_delete(deleted=False, member_count=7)
    mock_members.return_value = [{"id": f"u{i}", "username": f"Name {i}"} for i in range(7)]

    with pytest.raises(ValidationError) as exc_info:
        delete_group(5, "admin-1")

    payload = exc_info.value.payload
    assert payload["member_count"] == 7
    assert payload["member_names"] == [f"Name {i}" for i in range(5)]


@patch(f'{SERVICE}.remove_empty_group')
@patch(f'{SERVICE}.query_groups')
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_delete_empty_group_succeeds(mock_get_user, mock_query, mock_remove_empty, admin_user):
    mock_get_user.return_value = admin_user
    mock_query.return_value = {"group_id": 5, "tenant_id": "t1"}
    mock_remove_empty.return_value = _locked_delete()

    assert delete_group(5, "admin-1") is True
    mock_remove_empty.assert_called_once_with(group_id=5, updated_by="admin-1")


# ──────────────────────────────────────────────────────────────────────────────
# Role gate on all four write operations
# ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("operation, args, expected_error", [
    (create_group, {"tenant_id": "t1", "group_name": "G", "user_id": "user-1"}, ForbiddenError),
    (update_group, {"group_id": 5, "updates": {"group_name": "G"}, "user_id": "user-1"}, UnauthorizedError),
    (move_group, {"group_id": 5, "new_parent_id": 2, "user_id": "user-1"}, UnauthorizedError),
    (delete_group, {"group_id": 5, "user_id": "user-1"}, UnauthorizedError),
])
@patch(f'{SERVICE}.get_user_tenant_by_user_id')
def test_non_admin_write_operations_rejected(mock_get_user, operation, args, expected_error):
    mock_get_user.return_value = {"user_id": "user-1", "tenant_id": "t1", "user_role": "USER"}

    with pytest.raises(expected_error, match="not authorized"):
        operation(**args)