# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import types
import importlib.machinery
from contextlib import contextmanager
from contracts.errors.exceptions import (
    ForbiddenError,
    NotFoundException,
    TenantResourceLimitError,
    UnauthorizedError,
    ValidationError,
)
import sys
import pytest
from unittest.mock import patch, MagicMock

# Mock external dependencies before importing
sys.modules['psycopg2'] = MagicMock()
boto3_module = types.ModuleType("boto3")
boto3_module.client = MagicMock()
boto3_module.resource = MagicMock()
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
sys.modules['boto3'] = boto3_module

# Patch storage factory and MinIO config validation to avoid errors during initialization
# These patches must be started before any imports that use MinioClient
storage_client_mock = MagicMock()
minio_client_mock = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config',
      return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate',
      lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient',
      return_value=minio_client_mock).start()


from management.services.identity.groups import (
    get_group_info,
    get_groups_by_tenant,
    get_tenant_default_group_id,
    set_tenant_default_group_id,
    create_group,
    update_group,
    delete_group,
    add_user_to_single_group,
    remove_user_from_single_group,
    get_group_users,
    add_user_to_groups,
    update_group_members,
    batch_delete_groups,
    batch_move_groups,
    _topmost_groups
)
from test.backend.configuration.helpers import system_config_snapshot
# These imports are used in the patch decorators, not directly in the test functions


@pytest.fixture
def mock_user_info():
    """Mock user tenant information"""
    return {
        "user_tenant_id": 1,
        "user_id": "test_user",
        "tenant_id": "test_tenant",
        "user_role": "ADMIN"
    }


@pytest.fixture
def mock_group_info():
    """Mock group information"""
    return {
        "group_id": 123,
        "tenant_id": "test_tenant",
        "group_name": "Test Group",
        "group_description": "Test group description",
        "parent_group_id": None,
        "group_path": "/123/"
    }


@pytest.fixture(autouse=True)
def _default_member_limit(monkeypatch):
    """The member limit is applied by the database layer, so the snapshot is installed there."""
    monkeypatch.setattr(
        "management.db.identity.group.get_config_snapshot",
        lambda: system_config_snapshot(),
    )


@pytest.fixture(autouse=True)
def _default_tenant_membership(monkeypatch):
    """Requested members belong to the group's tenant unless a test says otherwise.

    The membership tenant check reads the database; these service tests assert
    orchestration, so the lookup is answered locally and stays overridable.
    """
    monkeypatch.setattr(
        "management.services.identity.groups.get_user_tenant_in_tenant",
        lambda user_id, tenant_id: {"user_id": user_id, "tenant_id": tenant_id},
    )


@pytest.fixture
def fake_sessions():
    """Capture sessions opened by the service and mirror get_db_session semantics.

    The real context manager commits on success and rolls back on exception;
    the fake records both so tests can assert the transaction outcome.
    """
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

    with patch('management.services.identity.groups.get_db_session', side_effect=_ctx):
        yield sessions


@patch('management.services.identity.groups.query_groups')
def test_get_group_info_single(mock_query_groups):
    """Test getting single group"""
    mock_query_groups.return_value = {
        "group_id": 123, "group_name": "Test Group"}

    result = get_group_info(123)

    assert result["group_id"] == 123
    assert result["group_name"] == "Test Group"
    mock_query_groups.assert_called_once_with(123)


@patch('management.services.identity.groups.query_groups')
def test_get_group_info_not_found(mock_query_groups):
    """Test getting non-existent group"""
    mock_query_groups.return_value = None

    with pytest.raises(NotFoundException, match="Group 123 not found"):
        get_group_info(123)


@patch('management.services.identity.groups.query_groups')
def test_get_group_info_multiple_groups(mock_query_groups):
    """Test getting multiple groups by list of IDs"""
    mock_groups = [
        {"group_id": 1, "group_name": "Group 1", "group_description": "Desc 1"},
        {"group_id": 2, "group_name": "Group 2", "group_description": "Desc 2"}
    ]
    mock_query_groups.return_value = mock_groups

    result = get_group_info([1, 2])

    assert len(result) == 2
    assert result[0]["group_id"] == 1
    assert result[0]["group_name"] == "Group 1"
    assert result[0]["group_description"] == "Desc 1"
    assert result[1]["group_id"] == 2
    assert result[1]["group_name"] == "Group 2"
    assert result[1]["group_description"] == "Desc 2"
    mock_query_groups.assert_called_once_with([1, 2])


@patch('management.services.identity.groups.query_groups')
def test_get_group_info_string_group_ids(mock_query_groups):
    """Test getting groups by comma-separated string of IDs"""
    mock_groups = [
        {"group_id": 1, "group_name": "Group 1", "group_description": "Desc 1"}
    ]
    mock_query_groups.return_value = mock_groups

    result = get_group_info("1")

    assert len(result) == 1
    assert result[0]["group_id"] == 1
    assert result[0]["group_name"] == "Group 1"
    assert result[0]["group_description"] == "Desc 1"
    mock_query_groups.assert_called_once_with("1")


@patch('management.services.identity.groups.count_users_by_group_ids')
@patch('management.services.identity.groups.query_groups_by_tenant')
def test_get_groups_by_tenant_success_with_pagination(mock_query_groups_by_tenant, mock_count_users):
    """Test getting groups by tenant with pagination"""
    mock_result = {
        "groups": [
            {"group_id": 1, "group_name": "Group 1", "group_description": "Desc 1",
             "parent_group_id": None, "group_path": "/1/"},
            {"group_id": 2, "group_name": "Group 2", "group_description": "Desc 2",
             "parent_group_id": 1, "group_path": "/1/2/"}
        ],
        "total": 2
    }
    mock_query_groups_by_tenant.return_value = mock_result
    # Return different counts from the single batch query.
    mock_count_users.return_value = {1: 5, 2: 3}

    result = get_groups_by_tenant("test_tenant", page=1, page_size=10, sort_by="created_at", sort_order="desc")

    assert result["total"] == 2
    assert len(result["groups"]) == 2
    assert result["groups"][0]["group_id"] == 1
    assert result["groups"][0]["group_name"] == "Group 1"
    assert result["groups"][0]["group_description"] == "Desc 1"
    assert result["groups"][0]["user_count"] == 5  # Check user count
    assert result["groups"][0]["parent_group_id"] is None
    assert result["groups"][0]["group_path"] == "/1/"
    assert result["groups"][1]["group_id"] == 2
    assert result["groups"][1]["group_name"] == "Group 2"
    assert result["groups"][1]["group_description"] == "Desc 2"
    assert result["groups"][1]["user_count"] == 3  # Check user count
    assert result["groups"][1]["parent_group_id"] == 1
    assert result["groups"][1]["group_path"] == "/1/2/"
    mock_query_groups_by_tenant.assert_called_once_with("test_tenant", 1, 10, "created_at", "desc")
    # The page is counted in one batch.
    assert mock_count_users.call_count == 1


@patch('management.services.identity.groups.count_users_by_group_ids')
@patch('management.services.identity.groups.query_groups_by_tenant')
def test_get_groups_by_tenant_success_without_pagination(mock_query_groups_by_tenant, mock_count_users):
    """Test getting groups by tenant without pagination (returns all data)"""
    mock_result = {
        "groups": [
            {"group_id": 1, "group_name": "Group 1", "group_description": "Desc 1"},
            {"group_id": 2, "group_name": "Group 2", "group_description": "Desc 2"},
            {"group_id": 3, "group_name": "Group 3", "group_description": "Desc 3"}
        ],
        "total": 3
    }
    mock_query_groups_by_tenant.return_value = mock_result
    mock_count_users.return_value = {1: 5, 2: 3, 3: 7}

    result = get_groups_by_tenant("test_tenant", page=None, page_size=None)

    assert result["total"] == 3
    assert len(result["groups"]) == 3
    assert result["groups"][0]["user_count"] == 5
    assert result["groups"][1]["user_count"] == 3
    assert result["groups"][2]["user_count"] == 7
    mock_query_groups_by_tenant.assert_called_once_with("test_tenant", None, None, "created_at", "desc")
    assert mock_count_users.call_count == 1


@patch('management.services.identity.groups.count_users_by_group_ids')
@patch('management.services.identity.groups.query_groups_by_tenant')
def test_get_groups_by_tenant_success_with_asc_sort(mock_query_groups_by_tenant, mock_count_users):
    """Test getting groups by tenant with ascending sort order"""
    mock_result = {
        "groups": [
            {"group_id": 1, "group_name": "Group 1", "group_description": "Desc 1"}
        ],
        "total": 1
    }
    mock_query_groups_by_tenant.return_value = mock_result
    mock_count_users.return_value = {1: 5}

    result = get_groups_by_tenant("test_tenant", page=1, page_size=10, sort_by="created_at", sort_order="asc")

    assert result["total"] == 1
    assert len(result["groups"]) == 1
    assert result["groups"][0]["user_count"] == 5
    mock_query_groups_by_tenant.assert_called_once_with("test_tenant", 1, 10, "created_at", "asc")
    assert mock_count_users.call_count == 1


@patch('management.services.identity.groups.count_users_by_group_ids')
@patch('management.services.identity.groups.query_groups_by_tenant')
def test_get_groups_by_tenant_empty_list(mock_query_groups_by_tenant, mock_count_users):
    """Test getting groups by tenant when no groups exist"""
    mock_result = {
        "groups": [],
        "total": 0
    }
    mock_query_groups_by_tenant.return_value = mock_result

    result = get_groups_by_tenant("test_tenant", page=1, page_size=10)

    assert result["total"] == 0
    assert len(result["groups"]) == 0
    mock_query_groups_by_tenant.assert_called_once_with("test_tenant", 1, 10, "created_at", "desc")
    # No member count is read when there are no groups
    assert mock_count_users.call_count == 0


@patch('management.services.identity.groups.count_users_by_group_ids')
@patch('management.services.identity.groups.query_groups_by_tenant')
def test_get_groups_by_tenant_with_search(mock_query_groups_by_tenant, mock_count_users):
    """Test that a group search term is forwarded to the database layer."""
    mock_query_groups_by_tenant.return_value = {
        "groups": [{"group_id": 1, "group_name": "Engineering"}], "total": 1
    }
    mock_count_users.return_value = {1: 2}

    result = get_groups_by_tenant("test_tenant", 1, 10, search="eng")

    assert result["total"] == 1
    assert result["groups"][0]["user_count"] == 2
    mock_query_groups_by_tenant.assert_called_once_with(
        "test_tenant", 1, 10, "created_at", "desc", "eng"
    )


@patch('management.services.identity.groups.count_users_by_group_ids')
@patch('management.services.identity.groups.query_groups_by_tenant')
def test_get_groups_by_tenant_with_missing_group_id(mock_query_groups_by_tenant, mock_count_users):
    """Test getting groups by tenant when group_id is missing in result"""
    mock_result = {
        "groups": [
            {"group_name": "Group 1", "group_description": "Desc 1"}  # Missing group_id
        ],
        "total": 1
    }
    mock_query_groups_by_tenant.return_value = mock_result

    result = get_groups_by_tenant("test_tenant", page=1, page_size=10)

    assert result["total"] == 1
    assert len(result["groups"]) == 1
    assert result["groups"][0]["user_count"] == 0  # Should default to 0 when group_id is missing
    assert mock_count_users.call_count == 0  # Should not be called when group_id is missing




@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.add_group')
@patch('management.services.identity.groups.query_groups')
def test_create_group_success(mock_query_groups, mock_add_group, mock_get_user, mock_user_info, fake_sessions):
    """Test creating group successfully; hierarchy checks now live in add_group under the tenant lock"""
    mock_get_user.return_value = mock_user_info
    mock_add_group.return_value = 123
    mock_query_groups.return_value = {"group_id": 123, "parent_group_id": None, "group_path": "/123/"}

    result = create_group(
        tenant_id="test_tenant",
        group_name="Test Group",
        group_description="Description",
        user_id="test_user"
    )

    assert result["group_id"] == 123
    assert result["group_name"] == "Test Group"
    assert result["parent_group_id"] is None
    assert result["group_path"] == "/123/"
    session = fake_sessions[0]
    mock_add_group.assert_called_once_with(
        tenant_id="test_tenant",
        group_name="Test Group",
        group_description="Description",
        created_by="test_user",
        parent_group_id=None,
        db_session=session
    )
    session.commit.assert_called_once()
    session.rollback.assert_not_called()


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
def test_create_group_unauthorized(mock_get_user, mock_user_info):
    """Test creating group with unauthorized user"""
    mock_user_info["user_role"] = "USER"
    mock_get_user.return_value = mock_user_info

    with pytest.raises(ForbiddenError, match="not authorized to create groups"):
        create_group(
            tenant_id="test_tenant",
            group_name="Test Group",
            user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.add_group')
def test_create_group_duplicate_name(mock_add_group, mock_get_user, mock_user_info, fake_sessions):
    """Test creating group with a sibling duplicate name rejected inside add_group"""
    mock_get_user.return_value = mock_user_info
    mock_add_group.side_effect = ValidationError("Group name 'Test Group' already exists under this parent")

    with pytest.raises(ValidationError, match="Group name 'Test Group' already exists"):
        create_group(
            tenant_id="test_tenant",
            group_name="Test Group",
            group_description="Description",
            user_id="test_user"
        )

    fake_sessions[0].rollback.assert_called_once()


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
def test_create_group_user_not_found(mock_get_user):
    """Test creating group when user doesn't exist"""
    mock_get_user.return_value = None

    with pytest.raises(NotFoundException, match="User test_user not found"):
        create_group(
            tenant_id="test_tenant",
            group_name="Test Group",
            user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.modify_group')
def test_update_group_success(mock_modify_group, mock_query_groups, mock_get_user, mock_user_info, mock_group_info):
    """Test updating group successfully; the rename is written by modify_group"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = mock_group_info
    mock_modify_group.return_value = True

    result = update_group(
        group_id=123,
        updates={"group_name": "Updated Group"},
        user_id="test_user"
    )

    assert result is True
    mock_modify_group.assert_called_once_with(
        group_id=123,
        updates={"group_name": "Updated Group"},
        updated_by="test_user"
    )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
def test_update_group_not_found(mock_query_groups, mock_get_user, mock_user_info):
    """Test updating non-existent group"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = None

    with pytest.raises(NotFoundException, match="Group 123 not found"):
        update_group(
            group_id=123,
            updates={"group_name": "Updated Group"},
            user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
def test_update_group_user_not_found(mock_get_user):
    """Test updating group when user doesn't exist"""
    mock_get_user.return_value = None

    with pytest.raises(NotFoundException, match="User test_user not found"):
        update_group(
            group_id=123,
            updates={"group_name": "Updated Group"},
            user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
def test_update_group_unauthorized_role(mock_get_user, mock_user_info):
    """Test updating group with insufficient user permissions"""
    mock_user_info["user_role"] = "USER"
    mock_get_user.return_value = mock_user_info

    with pytest.raises(UnauthorizedError, match="not authorized to update groups"):
        update_group(
            group_id=123,
            updates={"group_name": "Updated Group"},
            user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.modify_group')
def test_update_group_duplicate_name(mock_modify_group, mock_query_groups, mock_get_user, mock_user_info, mock_group_info):
    """A sibling duplicate name is rejected by the one check that runs inside the tenant lock

    modify_group owns that check. The service must not repeat it beforehand
    without the lock, where a concurrent rename could invalidate the answer.
    """
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = mock_group_info
    mock_modify_group.side_effect = ValidationError("Group name 'Test Group' already exists under this parent")

    with pytest.raises(ValidationError, match="already exists under this parent"):
        update_group(
            group_id=123,
            updates={"group_name": "Test Group"},  # Trying to rename to existing sibling name
            user_id="test_user"
        )

    mock_modify_group.assert_called_once_with(
        group_id=123, updates={"group_name": "Test Group"}, updated_by="test_user"
    )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.remove_empty_group')
def test_delete_group_success(mock_remove_empty, mock_query_groups, mock_get_user, mock_user_info, mock_group_info):
    """Test deleting an empty group (no active children, no members) successfully"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = mock_group_info
    mock_remove_empty.return_value = {"deleted": True, "child_count": 0, "member_count": 0}

    result = delete_group(
        group_id=123,
        user_id="test_user"
    )

    assert result is True
    # Child and member checks run inside remove_empty_group under the tenant
    # lock, so the service no longer counts them on its own.
    mock_remove_empty.assert_called_once_with(
        group_id=123,
        updated_by="test_user"
    )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
def test_delete_group_user_not_found(mock_get_user):
    """Test deleting group when user doesn't exist"""
    mock_get_user.return_value = None

    with pytest.raises(NotFoundException, match="User test_user not found"):
        delete_group(
            group_id=123,
            user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
def test_delete_group_unauthorized_role(mock_get_user, mock_user_info):
    """Test deleting group with insufficient user permissions"""
    mock_user_info["user_role"] = "USER"
    mock_get_user.return_value = mock_user_info

    with pytest.raises(UnauthorizedError, match="not authorized to delete groups"):
        delete_group(
            group_id=123,
            user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
def test_delete_group_group_not_found(mock_query_groups, mock_get_user, mock_user_info):
    """Test deleting non-existent group"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = None

    with pytest.raises(NotFoundException, match="Group 123 not found"):
        delete_group(
            group_id=123,
            user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.remove_empty_group')
def test_delete_group_rejects_group_of_another_tenant(mock_remove_group, mock_query_groups, mock_get_user, mock_user_info, mock_group_info):
    """An administrator cannot delete a group that belongs to another tenant"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = {**mock_group_info, "tenant_id": "other_tenant"}

    with pytest.raises(NotFoundException, match="Group 123 not found"):
        delete_group(
            group_id=123,
            user_id="test_user"
        )

    mock_remove_group.assert_not_called()


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.remove_empty_group')
def test_delete_group_allows_su_to_delete_group_of_another_tenant(
    mock_remove_group, mock_query_groups, mock_get_user,
    mock_user_info, mock_group_info,
):
    """A super administrator may delete a group that belongs to another tenant"""
    mock_get_user.return_value = {**mock_user_info, "user_role": "SU"}
    mock_query_groups.return_value = {**mock_group_info, "tenant_id": "other_tenant"}
    mock_remove_group.return_value = {"deleted": True, "child_count": 0, "member_count": 0}

    assert delete_group(
        group_id=123,
        user_id="test_user"
    ) is True

    mock_remove_group.assert_called_once_with(
        group_id=123,
        updated_by="test_user"
    )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.add_user_to_group')
@patch('management.services.identity.groups.check_user_in_group')
def test_add_user_to_single_group_success(mock_check_user, mock_add_user, mock_query_groups, mock_get_user, mock_user_info, mock_group_info):
    """Test adding user to group successfully"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = mock_group_info
    mock_check_user.return_value = False
    mock_add_user.return_value = 456

    result = add_user_to_single_group(
        group_id=123,
        user_id="member_user",
        current_user_id="test_user"
    )

    assert result["group_user_id"] == 456
    assert result["already_member"] is False
    mock_add_user.assert_called_once_with(
        group_id=123,
        user_id="member_user",
        created_by="test_user"
    )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.check_user_in_group')
def test_add_user_to_single_group_already_member(mock_check_user, mock_query_groups, mock_get_user, mock_user_info, mock_group_info):
    """Test adding user who is already in group"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = mock_group_info
    mock_check_user.return_value = True

    result = add_user_to_single_group(
        group_id=123,
        user_id="member_user",
        current_user_id="test_user"
    )

    assert result["already_member"] is True
    assert result["group_id"] == 123


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
def test_add_user_to_single_group_current_user_not_found(mock_get_user):
    """Test adding user to group when current user doesn't exist"""
    mock_get_user.return_value = None

    with pytest.raises(UnauthorizedError, match="User test_user not found"):
        add_user_to_single_group(
            group_id=123,
            user_id="member_user",
            current_user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
def test_add_user_to_single_group_group_not_found(mock_query_groups, mock_get_user, mock_user_info):
    """Test adding user to non-existent group"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = None

    with pytest.raises(NotFoundException, match="Group 123 not found"):
        add_user_to_single_group(
            group_id=123,
            user_id="member_user",
            current_user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.query_group_users')
def test_get_group_users_success(mock_query_users, mock_query_groups, mock_get_user, mock_group_info):
    """Test getting group users successfully"""
    mock_query_groups.return_value = mock_group_info
    mock_users = [{"user_id": "user1"}, {"user_id": "user2"}]
    mock_query_users.return_value = mock_users

    # Mock get_user_tenant_by_user_id to return user info for each user
    def mock_user_info(user_id):
        if user_id == "user1":
            return {"user_id": "user1", "user_email": "user1@example.com", "user_role": "USER",
                    "user_roles": ["USER", "R123"]}
        elif user_id == "user2":
            return {"user_id": "user2", "user_email": "user2@example.com", "user_role": "ADMIN"}
        return None

    mock_get_user.side_effect = mock_user_info

    with patch("management.db.identity.custom_role.role_names_for", return_value={"R123": "Editors"}) as names:
        result = get_group_users(123)
    names.assert_called_once_with(["R123"])
    assert result[0]["role_names"] == {"R123": "Editors"}
    assert result[1]["role_names"] == {}

    assert len(result) == 2
    assert result[0]["id"] == "user1"
    assert result[0]["username"] == "user1@example.com"
    assert result[0]["role"] == "USER"
    assert result[1]["id"] == "user2"
    assert result[1]["username"] == "user2@example.com"
    assert result[1]["role"] == "ADMIN"
    mock_query_users.assert_called_once_with(123)
    # get_user_tenant_by_user_id should be called for each user
    assert mock_get_user.call_count == 2


@patch('management.services.identity.groups.add_user_to_single_group')
def test_add_user_to_groups(mock_add_user):
    """Test adding user to multiple groups"""
    mock_add_user.side_effect = [
        {"group_id": 1, "user_id": "user_123", "already_member": False},
        {"group_id": 2, "user_id": "user_123", "already_member": False}
    ]

    result = add_user_to_groups("user_123", [1, 2], "admin_user")

    assert len(result) == 2
    assert result[0]["group_id"] == 1
    assert result[1]["group_id"] == 2


@patch('management.services.identity.groups.add_user_to_single_group')
def test_add_user_to_groups_with_exception(mock_add_user):
    """Test adding user to multiple groups with exception handling"""
    mock_add_user.side_effect = [
        {"group_id": 1, "user_id": "user_123", "already_member": False},
        Exception("Group not found")  # Simulate exception for second group
    ]

    result = add_user_to_groups("user_123", [1, 2], "admin_user")

    assert len(result) == 2
    assert result[0]["group_id"] == 1
    assert result[0]["already_member"] is False
    assert result[1]["group_id"] == 2
    assert result[1]["error"] == "Group not found"


@patch('management.services.identity.groups.tenant_service.get_tenant_info')
def test_get_tenant_default_group_id_success(mock_get_tenant_info):
    """Test getting tenant default group ID successfully"""
    mock_get_tenant_info.return_value = {"default_group_id": "123"}

    result = get_tenant_default_group_id("test_tenant")

    assert result == 123
    mock_get_tenant_info.assert_called_once_with("test_tenant")


@patch('management.services.identity.groups.tenant_service.get_tenant_info')
def test_get_tenant_default_group_id_no_default(mock_get_tenant_info):
    """Test getting tenant default group ID when none is set"""
    mock_get_tenant_info.return_value = {"default_group_id": ""}

    result = get_tenant_default_group_id("test_tenant")

    assert result is None
    mock_get_tenant_info.assert_called_once_with("test_tenant")


@patch('management.services.identity.groups.tenant_service.get_tenant_info')
def test_get_tenant_default_group_id_exception(mock_get_tenant_info):
    """Test getting tenant default group ID when exception occurs"""
    mock_get_tenant_info.side_effect = Exception("Database error")

    result = get_tenant_default_group_id("test_tenant")

    assert result is None


@patch('management.services.identity.groups.tenant_service.get_tenant_info')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.get_single_config_info')
@patch('management.services.identity.groups.update_config_by_tenant_config_id')
def test_set_tenant_default_group_id_update_existing(mock_update_config, mock_get_config, mock_query_groups, mock_get_tenant_info):
    """Test setting tenant default group ID by updating existing config"""
    mock_get_tenant_info.return_value = {"tenant_id": "test_tenant"}
    mock_query_groups.return_value = {"tenant_id": "test_tenant"}
    mock_get_config.return_value = {"tenant_config_id": 456}
    mock_update_config.return_value = True

    result = set_tenant_default_group_id("test_tenant", 123, "user_123")

    assert result is True
    mock_update_config.assert_called_once_with(456, "123")


@patch('management.services.identity.groups.tenant_service.get_tenant_info')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.get_single_config_info')
@patch('management.services.identity.groups.insert_config')
def test_set_tenant_default_group_id_create_new(mock_insert_config, mock_get_config, mock_query_groups, mock_get_tenant_info):
    """Test setting tenant default group ID by creating new config"""
    mock_get_tenant_info.return_value = {"tenant_id": "test_tenant"}
    mock_query_groups.return_value = {"tenant_id": "test_tenant"}
    mock_get_config.return_value = None  # No existing config
    mock_insert_config.return_value = True

    result = set_tenant_default_group_id("test_tenant", 123, "user_123")

    assert result is True
    mock_insert_config.assert_called_once()
    call_args = mock_insert_config.call_args[0][0]  # Get the dict argument
    assert call_args["tenant_id"] == "test_tenant"
    assert call_args["config_key"] == "DEFAULT_GROUP_ID"
    assert call_args["config_value"] == "123"


@patch('management.services.identity.groups.tenant_service.get_tenant_info')
def test_set_tenant_default_group_id_tenant_not_found(mock_get_tenant_info):
    """Test setting tenant default group ID when tenant doesn't exist"""
    mock_get_tenant_info.return_value = None

    with pytest.raises(NotFoundException, match="Tenant test_tenant not found"):
        set_tenant_default_group_id("test_tenant", 123, "user_123")


@patch('management.services.identity.groups.tenant_service.get_tenant_info')
@patch('management.services.identity.groups.query_groups')
def test_set_tenant_default_group_id_group_not_found(mock_query_groups, mock_get_tenant_info):
    """Test setting tenant default group ID when group doesn't exist"""
    mock_get_tenant_info.return_value = {"tenant_id": "test_tenant"}
    mock_query_groups.return_value = None

    with pytest.raises(NotFoundException, match="Group 123 not found"):
        set_tenant_default_group_id("test_tenant", 123, "user_123")


@patch('management.services.identity.groups.tenant_service.get_tenant_info')
@patch('management.services.identity.groups.query_groups')
def test_set_tenant_default_group_id_wrong_tenant(mock_query_groups, mock_get_tenant_info):
    """Test setting tenant default group ID when group belongs to different tenant"""
    mock_get_tenant_info.return_value = {"tenant_id": "test_tenant"}
    mock_query_groups.return_value = {"tenant_id": "other_tenant"}

    with pytest.raises(ValidationError, match="Group 123 does not belong to tenant test_tenant"):
        set_tenant_default_group_id("test_tenant", 123, "user_123")


@patch('management.services.identity.groups.tenant_service.get_tenant_info')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.get_single_config_info')
@patch('management.services.identity.groups.update_config_by_tenant_config_id')
def test_set_tenant_default_group_id_update_failure(mock_update_config, mock_get_config, mock_query_groups, mock_get_tenant_info):
    """Test setting tenant default group ID when update fails"""
    mock_get_tenant_info.return_value = {"tenant_id": "test_tenant"}
    mock_query_groups.return_value = {"tenant_id": "test_tenant"}
    mock_get_config.return_value = {"tenant_config_id": 456}
    mock_update_config.return_value = False

    result = set_tenant_default_group_id("test_tenant", 123, "user_123")

    assert result is False


@patch('management.services.identity.groups.tenant_service.get_tenant_info')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.get_single_config_info')
@patch('management.services.identity.groups.insert_config')
def test_set_tenant_default_group_id_exception_handling(mock_insert_config, mock_get_config, mock_query_groups, mock_get_tenant_info):
    """Test exception handling in set_tenant_default_group_id"""
    mock_get_tenant_info.return_value = {"tenant_id": "test_tenant"}
    mock_query_groups.return_value = {"tenant_id": "test_tenant"}
    mock_get_config.return_value = None  # No existing config
    mock_insert_config.side_effect = Exception("Database connection failed")

    with pytest.raises(ValidationError, match="Failed to set default group: Database connection failed"):
        set_tenant_default_group_id("test_tenant", 123, "user_123")


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.remove_user_from_group')
def test_remove_user_from_single_group_success(mock_remove_user, mock_query_groups, mock_get_user, mock_user_info, mock_group_info):
    """Test removing user from group successfully"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = mock_group_info
    mock_remove_user.return_value = True

    result = remove_user_from_single_group(
        group_id=123,
        user_id="member_user",
        current_user_id="test_user"
    )

    assert result is True
    mock_remove_user.assert_called_once_with(
        group_id=123,
        user_id="member_user",
        updated_by="test_user"
    )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
def test_remove_user_from_single_group_unauthorized_user_not_found(mock_get_user):
    """Test removing user from group when current user doesn't exist"""
    mock_get_user.return_value = None

    with pytest.raises(UnauthorizedError, match="User test_user not found"):
        remove_user_from_single_group(
            group_id=123,
            user_id="member_user",
            current_user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
def test_remove_user_from_single_group_unauthorized_role(mock_get_user, mock_user_info):
    """Test removing user from group with insufficient permissions"""
    mock_user_info["user_role"] = "USER"
    mock_get_user.return_value = mock_user_info

    with pytest.raises(UnauthorizedError, match="not authorized to manage group memberships"):
        remove_user_from_single_group(
            group_id=123,
            user_id="member_user",
            current_user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
def test_remove_user_from_single_group_group_not_found(mock_query_groups, mock_get_user, mock_user_info):
    """Test removing user from group when group doesn't exist"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = None

    with pytest.raises(NotFoundException, match="Group 123 not found"):
        remove_user_from_single_group(
            group_id=123,
            user_id="member_user",
            current_user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.replace_group_members')
def test_update_group_members_success(
    mock_replace_members,
    mock_query_groups,
    mock_get_user,
    mock_user_info
):
    """Test successfully updating group members"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = {
        "group_id": 123, "group_name": "Test Group", "tenant_id": "test_tenant",
    }

    # Target members: user2, user3 (remove user1, add user3)
    mock_replace_members.return_value = {"added_count": 1, "removed_count": 1}

    result = update_group_members(
        group_id=123,
        user_ids=["user2", "user3"],
        current_user_id="test_user"
    )

    assert result == {
        "group_id": 123,
        "added_count": 1,
        "removed_count": 1,
        "total_members": 2
    }

    # The whole list is applied by one database call, so the counts it reports
    # are the counts of the list that was requested.
    mock_replace_members.assert_called_once_with(123, ["user2", "user3"], operator_id="test_user")


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.replace_group_members')
def test_update_group_members_counts_a_repeated_user_once(
    mock_replace_members,
    mock_query_groups,
    mock_get_user,
    mock_user_info
):
    """Naming the same user twice does not use up two places."""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = {
        "group_id": 123, "group_name": "Test Group", "tenant_id": "test_tenant",
    }
    mock_replace_members.return_value = {"added_count": 2, "removed_count": 0}

    result = update_group_members(
        group_id=123,
        user_ids=["user1", "user2", "user1"],
        current_user_id="test_user"
    )

    assert result["total_members"] == 2


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.replace_group_members')
def test_update_group_members_unauthorized_role(mock_replace_members, mock_query_groups, mock_get_user):
    """A caller without a group management role writes nothing."""
    mock_get_user.return_value = {
        "user_tenant_id": 2,
        "user_id": "plain_user",
        "tenant_id": "test_tenant",
        "user_role": "USER"
    }

    with pytest.raises(UnauthorizedError, match="not authorized to manage group memberships"):
        update_group_members(
            group_id=123,
            user_ids=["user1", "user2"],
            current_user_id="plain_user"
        )

    mock_replace_members.assert_not_called()


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.replace_group_members')
def test_update_group_members_reports_the_limit_of_the_requested_list(
    mock_replace_members,
    mock_query_groups,
    mock_get_user,
    mock_user_info
):
    """A list the database layer refuses is not turned into a partial result."""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = {
        "group_id": 123, "group_name": "Test Group", "tenant_id": "test_tenant",
    }
    mock_replace_members.side_effect = TenantResourceLimitError(
        "Group member limit reached: maximum 2 members per group",
        resource="group_members",
        scope="group",
        limit=2,
        current_count=3,
    )

    with pytest.raises(TenantResourceLimitError):
        update_group_members(
            group_id=123,
            user_ids=["user1", "user2", "user3"],
            current_user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
def test_update_group_members_unauthorized_user_not_found(mock_get_user):
    """Test updating group members when current user doesn't exist"""
    mock_get_user.return_value = None

    with pytest.raises(UnauthorizedError, match="User test_user not found"):
        update_group_members(
            group_id=123,
            user_ids=["user1", "user2"],
            current_user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
def test_update_group_members_group_not_found(mock_query_groups, mock_get_user, mock_user_info):
    """Test updating group members when group doesn't exist"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = None

    with pytest.raises(NotFoundException, match="Group 123 not found"):
        update_group_members(
            group_id=123,
            user_ids=["user1", "user2"],
            current_user_id="test_user"
        )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.remove_group_subtrees')
def test_batch_delete_groups_success(mock_remove_subtrees, mock_query_groups, mock_get_user, mock_user_info):
    """Batch delete cascades into subtrees and unbinds members instead of rejecting"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = [{"group_id": 5, "tenant_id": "test_tenant"}]
    mock_remove_subtrees.return_value = {
        "deleted_group_ids": [5, 6, 7],
        "deleted_count": 3,
        "unbound_member_count": 4,
    }

    result = batch_delete_groups(group_ids=[5], user_id="test_user")

    assert result["deleted_count"] == 3
    assert result["unbound_member_count"] == 4
    assert result["requested_count"] == 1
    assert result["deleted_group_ids"] == [5, 6, 7]
    mock_remove_subtrees.assert_called_once_with(
        group_ids=[5], updated_by="test_user",
        expected_group_ids=None, expected_member_binding_count=None,
    )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.remove_group_subtrees')
def test_batch_delete_groups_passes_the_confirmed_scope_through(
        mock_remove_subtrees, mock_query_groups, mock_get_user, mock_user_info):
    """The expected scope the client confirmed reaches the database layer unchanged."""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = [{"group_id": 5, "tenant_id": "test_tenant"}]
    mock_remove_subtrees.return_value = {
        "deleted_group_ids": [5, 6], "deleted_count": 2, "unbound_member_count": 1,
    }

    batch_delete_groups(
        group_ids=[5], user_id="test_user",
        expected_group_ids=[5, 6], expected_member_binding_count=1,
    )

    mock_remove_subtrees.assert_called_once_with(
        group_ids=[5], updated_by="test_user",
        expected_group_ids=[5, 6], expected_member_binding_count=1,
    )


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.remove_group_subtrees')
def test_batch_delete_groups_never_checks_children_or_members(mock_remove_subtrees, mock_query_groups, mock_get_user, mock_user_info):
    """A batch delete must not go through the single-delete guards.

    Those guards (remove_empty_group and its child/member counts) exist so an
    ordinary single delete never silently drops data; an explicit batch cascade
    is the opposite request, so consulting them would make the endpoint reject
    the very groups the user asked to remove.
    """
    mock_get_user.return_value = mock_user_info
    mock_query_groups.return_value = [{"group_id": 1, "tenant_id": "test_tenant"}]
    mock_remove_subtrees.return_value = {
        "deleted_group_ids": [1],
        "deleted_count": 1,
        "unbound_member_count": 0,
    }

    with patch('management.services.identity.groups.remove_empty_group') as mock_guarded_delete, \
         patch('management.services.identity.groups.get_group_users') as mock_members:
        batch_delete_groups(group_ids=[1], user_id="test_user")

    mock_guarded_delete.assert_not_called()
    mock_members.assert_not_called()


def test_batch_delete_groups_requires_ids():
    """An empty selection is a validation error, not a no-op success"""
    with pytest.raises(ValidationError, match="group_ids is required"):
        batch_delete_groups(group_ids=[], user_id="test_user")


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
def test_batch_delete_groups_user_not_found(mock_get_user):
    """Batch delete fails when the operator does not exist"""
    mock_get_user.return_value = None

    with pytest.raises(NotFoundException, match="User test_user not found"):
        batch_delete_groups(group_ids=[1], user_id="test_user")


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
def test_batch_delete_groups_unauthorized_role(mock_get_user, mock_user_info):
    """Batch delete rejects a role outside GROUP_MANAGE_ROLES"""
    mock_user_info["user_role"] = "USER"
    mock_get_user.return_value = mock_user_info

    with pytest.raises(UnauthorizedError, match="not authorized to delete groups"):
        batch_delete_groups(group_ids=[1], user_id="test_user")


def _tenant_group(group_id, group_path, tenant_id="test_tenant"):
    """Build a group row that carries the tenant of the mocked caller."""
    return {"group_id": group_id, "group_path": group_path, "tenant_id": tenant_id}


def _group_lookup(rows, parent=None):
    """Answer query_groups for a batch selection (list) and for the new parent (int)."""
    def _query(group_id):
        if isinstance(group_id, int):
            return parent
        return [row for row in rows if row["group_id"] in group_id]

    return _query


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.move_group_subtree')
def test_batch_move_groups_success(mock_move_subtree, mock_query_groups, mock_get_user, mock_user_info):
    """Every selected group moves under the same new parent"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.side_effect = _group_lookup(
        [_tenant_group(5, "/5/"), _tenant_group(6, "/6/")], parent=_tenant_group(9, "/9/")
    )
    mock_move_subtree.side_effect = [1, 3]

    result = batch_move_groups(group_ids=[5, 6], new_parent_id=9, user_id="test_user")

    assert result["moved_count"] == 2
    assert result["failed_count"] == 0
    assert result["failed"] == []
    assert result["moved"] == [
        {"group_id": 5, "updated_count": 1},
        {"group_id": 6, "updated_count": 3},
    ]
    assert mock_move_subtree.call_count == 2
    assert mock_move_subtree.call_args_list[0].kwargs == {
        "group_id": 5, "new_parent_id": 9, "updated_by": "test_user"
    }


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.move_group_subtree')
def test_batch_move_groups_to_top_level(mock_move_subtree, mock_query_groups, mock_get_user, mock_user_info):
    """Explicit null parent moves every group to top level"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.side_effect = _group_lookup([_tenant_group(5, "/5/")])
    mock_move_subtree.return_value = 1

    result = batch_move_groups(group_ids=[5], new_parent_id=None, user_id="test_user")

    assert result["moved_count"] == 1
    assert mock_move_subtree.call_args.kwargs["new_parent_id"] is None


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.move_group_subtree')
def test_batch_move_groups_partial_failure(mock_move_subtree, mock_query_groups, mock_get_user, mock_user_info):
    """A rejected group is reported while the remaining groups still move.

    A batch selection is not an atomic unit: one group hitting the level limit
    must not strand the others that the backend already accepted.
    """
    mock_get_user.return_value = mock_user_info
    mock_query_groups.side_effect = _group_lookup(
        [_tenant_group(5, "/5/"), _tenant_group(6, "/6/")], parent=_tenant_group(9, "/9/")
    )
    mock_move_subtree.side_effect = [1, ValidationError("exceeds max level")]

    result = batch_move_groups(group_ids=[5, 6], new_parent_id=9, user_id="test_user")

    assert result["moved_count"] == 1
    assert result["failed_count"] == 1
    assert result["moved"] == [{"group_id": 5, "updated_count": 1}]
    assert result["failed"][0]["group_id"] == 6
    assert "exceeds max level" in result["failed"][0]["reason"]


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.move_group_subtree')
def test_batch_move_groups_drops_redundant_descendant(mock_move_subtree, mock_query_groups, mock_get_user, mock_user_info):
    """Selecting an ancestor and its descendant moves only the ancestor.

    The ancestor's subtree move already carries the descendant along; moving it
    a second time would target a stale path and fail for no reason.
    """
    mock_get_user.return_value = mock_user_info
    mock_query_groups.side_effect = _group_lookup(
        [_tenant_group(5, "/5/"), _tenant_group(12, "/5/12/")], parent=_tenant_group(9, "/9/")
    )
    mock_move_subtree.return_value = 2

    result = batch_move_groups(group_ids=[5, 12], new_parent_id=9, user_id="test_user")

    assert result["moved_count"] == 1
    assert result["moved"] == [{"group_id": 5, "updated_count": 2}]
    mock_move_subtree.assert_called_once()


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
@patch('management.services.identity.groups.query_groups')
@patch('management.services.identity.groups.move_group_subtree')
def test_batch_move_groups_keeps_prefix_lookalike_sibling(mock_move_subtree, mock_query_groups, mock_get_user, mock_user_info):
    """'/1/5/' must not swallow '/1/50/': canonical paths end with a slash"""
    mock_get_user.return_value = mock_user_info
    mock_query_groups.side_effect = _group_lookup(
        [_tenant_group(5, "/1/5/"), _tenant_group(50, "/1/50/")], parent=_tenant_group(9, "/9/")
    )
    mock_move_subtree.return_value = 1

    result = batch_move_groups(group_ids=[5, 50], new_parent_id=9, user_id="test_user")

    assert result["moved_count"] == 2
    assert {item["group_id"] for item in result["moved"]} == {5, 50}


def test_batch_move_groups_requires_ids():
    """An empty selection is a validation error, not a no-op success"""
    with pytest.raises(ValidationError, match="group_ids is required"):
        batch_move_groups(group_ids=[], new_parent_id=9, user_id="test_user")


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
def test_batch_move_groups_unauthorized_role(mock_get_user, mock_user_info):
    """Batch move rejects a role outside GROUP_MANAGE_ROLES"""
    mock_user_info["user_role"] = "USER"
    mock_get_user.return_value = mock_user_info

    with pytest.raises(UnauthorizedError, match="not authorized to move groups"):
        batch_move_groups(group_ids=[1], new_parent_id=9, user_id="test_user")


@patch('management.services.identity.groups.get_user_tenant_by_user_id')
def test_batch_move_groups_user_not_found(mock_get_user):
    """Batch move fails when the operator does not exist"""
    mock_get_user.return_value = None

    with pytest.raises(NotFoundException, match="User test_user not found"):
        batch_move_groups(group_ids=[1], new_parent_id=9, user_id="test_user")


def test_topmost_groups_keeps_siblings():
    """Siblings have no requested ancestor, so all stay"""
    rows = [
        {"group_id": 5, "group_path": "/5/"},
        {"group_id": 6, "group_path": "/6/"},
    ]

    assert [row["group_id"] for row in _topmost_groups(rows)] == [5, 6]


def test_topmost_groups_drops_descendant():
    """A row whose path starts with another requested path is carried along"""
    rows = [
        {"group_id": 5, "group_path": "/1/5/"},
        {"group_id": 12, "group_path": "/1/5/12/"},
        {"group_id": 13, "group_path": "/1/5/12/13/"},
    ]

    assert [row["group_id"] for row in _topmost_groups(rows)] == [5]


def test_topmost_groups_keeps_prefix_lookalike():
    """'/1/5/' is not an ancestor of '/1/50/' thanks to the trailing slash"""
    rows = [
        {"group_id": 5, "group_path": "/1/5/"},
        {"group_id": 50, "group_path": "/1/50/"},
    ]

    assert [row["group_id"] for row in _topmost_groups(rows)] == [5, 50]


def test_topmost_groups_falls_back_to_id_path():
    """A row without a stored path still gets a canonical path to compare"""
    rows = [
        {"group_id": 7, "group_path": None},
        {"group_id": 8, "group_path": "/7/8/"},
    ]

    assert [row["group_id"] for row in _topmost_groups(rows)] == [7]


def test_topmost_groups_empty():
    """No rows means no roots"""
    assert _topmost_groups([]) == []
