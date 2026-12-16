# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The member limit of one group as the group service forwards it to the database layer."""
import importlib.machinery
import sys
import types
from contextlib import contextmanager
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
    TenantResourceLimitError,
    UnauthorizedError,
)
from management.db.identity.group import group_member_limit_error  # noqa: E402
from management.services.permission.identity.groups import (  # noqa: E402
    add_user_to_groups,
    create_group,
    update_group_members,
)

SERVICE = "management.services.permission.identity.groups"
ADMIN = {"user_id": "admin-a", "tenant_id": "tenant-a", "user_role": "ADMIN"}
GROUP = {"group_id": 5, "group_name": "G5", "tenant_id": "tenant-a"}
LIMIT = 3


@pytest.fixture
def group(monkeypatch):
    """An ADMIN who manages an existing group; member writes are captured instead of run."""
    monkeypatch.setattr(f"{SERVICE}.get_user_tenant_by_user_id", lambda user_id: dict(ADMIN))
    monkeypatch.setattr(f"{SERVICE}.query_groups", lambda group_id: dict(GROUP))
    # Every requested member belongs to the group's tenant; the limit is what these
    # tests exercise, so the tenant membership check always passes here.
    monkeypatch.setattr(
        f"{SERVICE}.get_user_tenant_in_tenant",
        lambda user_id, tenant_id: {"user_id": user_id, "tenant_id": tenant_id},
    )
    added, removed = MagicMock(name="add_user_to_single_group"), MagicMock(name="remove_user_from_single_group")
    added.return_value = {"group_user_id": 1, "group_id": 5, "user_id": "x", "already_member": False}
    removed.return_value = True
    monkeypatch.setattr(f"{SERVICE}.add_user_to_single_group", added)
    monkeypatch.setattr(f"{SERVICE}.remove_user_from_single_group", removed)
    return MagicMock(add=added, remove=removed, current=[])


@pytest.fixture
def replace(monkeypatch):
    """Capture the one database call that applies a whole member list."""
    written = MagicMock(name="replace_group_members")
    written.return_value = {"added_count": 1, "removed_count": 1}
    monkeypatch.setattr(f"{SERVICE}.replace_group_members", written)
    return written


def _set_list(user_ids):
    return [f"user-{index}" for index in range(user_ids)]


def test_update_group_members_applies_the_list_with_one_call(group, replace):
    """The service hands the requested list to one write and reports what it wrote."""
    result = update_group_members(5, ["user-0", "user-1"], "admin-a")

    replace.assert_called_once_with(5, ["user-0", "user-1"], operator_id="admin-a")
    assert result == {"group_id": 5, "added_count": 1, "removed_count": 1, "total_members": 2}


def test_update_group_members_reports_the_group_when_an_oversized_list_names_a_missing_group(monkeypatch):
    """The group is still looked up first: an unknown group is not found, whatever the list holds."""
    monkeypatch.setattr(f"{SERVICE}.get_user_tenant_by_user_id", lambda user_id: dict(ADMIN))
    monkeypatch.setattr(f"{SERVICE}.query_groups", lambda group_id: None)
    written = MagicMock(name="replace_group_members")
    monkeypatch.setattr(f"{SERVICE}.replace_group_members", written)

    with pytest.raises(NotFoundException, match="Group 5 not found"):
        update_group_members(5, _set_list(LIMIT + 1), "admin-a")

    written.assert_not_called()


def test_update_group_members_counts_a_repeated_user_once(group, replace):
    """Naming the same user twice does not use up two places."""
    replace.return_value = {"added_count": 2, "removed_count": 0}

    result = update_group_members(5, ["user-0", "user-1", "user-0"], "admin-a")

    assert result["total_members"] == 2


def test_update_group_members_refuses_a_caller_without_a_group_management_role(monkeypatch):
    """The memberships are written by one call, so the caller is authorized here."""
    monkeypatch.setattr(
        f"{SERVICE}.get_user_tenant_by_user_id",
        lambda user_id: {"user_id": user_id, "tenant_id": "tenant-a", "user_role": "USER"},
    )
    written = MagicMock(name="replace_group_members")
    monkeypatch.setattr(f"{SERVICE}.replace_group_members", written)

    with pytest.raises(UnauthorizedError, match="not authorized to manage group memberships"):
        update_group_members(5, ["user-0"], "plain-user")

    written.assert_not_called()


def test_update_group_members_does_not_turn_a_refused_list_into_a_partial_result(group, replace):
    """The limit of the requested list reaches the caller instead of being swallowed."""
    replace.side_effect = group_member_limit_error(current_count=LIMIT + 1, limit=LIMIT)

    with pytest.raises(TenantResourceLimitError) as exc_info:
        update_group_members(5, _set_list(LIMIT + 1), "admin-a")

    assert exc_info.value.resource == "group_members"
    assert (exc_info.value.limit, exc_info.value.current_count) == (LIMIT, LIMIT + 1)


def test_add_user_to_groups_reports_the_member_limit_with_its_code_and_details(group):
    """A full group is one failed row among the results, carrying the structured limit."""
    group.add.side_effect = [
        {"group_id": 1, "user_id": "user-1", "already_member": False},
        group_member_limit_error(current_count=LIMIT, limit=LIMIT),
    ]

    result = add_user_to_groups("user-1", [1, 5], "admin-a")

    assert result[0]["group_id"] == 1
    assert result[1] == {
        "group_id": 5,
        "user_id": "user-1",
        "error": f"Group member limit reached: maximum {LIMIT} members per group",
        "code": "120104",
        "details": {
            "resource": "group_members",
            "scope": "group",
            "limit": LIMIT,
            "current_count": LIMIT,
        },
    }


def test_add_user_to_groups_keeps_an_ordinary_failure_as_a_plain_reason(group):
    group.add.side_effect = NotFoundException("Group 5 not found")

    result = add_user_to_groups("user-1", [5], "admin-a")

    assert result == [{"group_id": 5, "user_id": "user-1", "error": "Group 5 not found"}]


@pytest.fixture
def sessions(monkeypatch):
    """Capture the transactions create_group opens and mirror get_db_session semantics."""
    sessions = []

    @contextmanager
    def _session(db_session=None):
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

    monkeypatch.setattr(f"{SERVICE}.get_db_session", _session)
    return sessions


def test_create_group_rolls_back_when_an_initial_member_reaches_the_limit(monkeypatch, sessions):
    """The group is not left behind without the members it was asked to start with."""
    monkeypatch.setattr(f"{SERVICE}.get_user_tenant_by_user_id", lambda user_id: dict(ADMIN))
    monkeypatch.setattr(f"{SERVICE}.get_user_tenant_in_tenant", lambda user_id, tenant_id: {"user_id": user_id})
    monkeypatch.setattr(f"{SERVICE}.add_group", lambda **kwargs: 12)
    monkeypatch.setattr(
        f"{SERVICE}.add_user_to_group",
        MagicMock(side_effect=[1, group_member_limit_error(current_count=1, limit=1)]),
    )

    with pytest.raises(TenantResourceLimitError):
        create_group("tenant-a", "G5", user_id="admin-a", user_ids=["user-1", "user-2"])

    assert len(sessions) == 1
    sessions[0].rollback.assert_called_once()
    sessions[0].commit.assert_not_called()
