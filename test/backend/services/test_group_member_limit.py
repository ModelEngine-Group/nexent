# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The member limit of one group as the group service applies it."""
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
)
from management.db.identity.group import group_member_limit_error  # noqa: E402
from management.services.permission.identity.groups import (  # noqa: E402
    add_user_to_groups,
    create_group,
    update_group_members,
)
from test.backend.configuration.helpers import system_config_snapshot  # noqa: E402

SERVICE = "management.services.permission.identity.groups"
ADMIN = {"user_id": "admin-a", "tenant_id": "tenant-a", "user_role": "ADMIN"}
GROUP = {"group_id": 5, "group_name": "G5", "tenant_id": "tenant-a"}
LIMIT = 3


@pytest.fixture
def limit(monkeypatch):
    """A small member limit so the boundary needs only a handful of users."""
    monkeypatch.setattr(
        f"{SERVICE}.get_config_snapshot", lambda: system_config_snapshot(MAX_GROUP_MEMBERS=LIMIT)
    )


def _members(*user_ids):
    return [{"id": user_id, "username": f"{user_id}@example.com", "role": "USER"} for user_id in user_ids]


@pytest.fixture
def group(monkeypatch):
    """An ADMIN who manages an existing group; member writes are captured instead of run."""
    monkeypatch.setattr(f"{SERVICE}.get_user_tenant_by_user_id", lambda user_id: dict(ADMIN))
    monkeypatch.setattr(f"{SERVICE}.query_groups", lambda group_id: dict(GROUP))
    added, removed = MagicMock(name="add_user_to_single_group"), MagicMock(name="remove_user_from_single_group")
    added.return_value = {"group_user_id": 1, "group_id": 5, "user_id": "x", "already_member": False}
    removed.return_value = True
    monkeypatch.setattr(f"{SERVICE}.add_user_to_single_group", added)
    monkeypatch.setattr(f"{SERVICE}.remove_user_from_single_group", removed)
    return MagicMock(add=added, remove=removed, current=[])


def _set_members(group, monkeypatch, *user_ids):
    monkeypatch.setattr(f"{SERVICE}.get_group_users", lambda group_id: _members(*user_ids))


def _set_list(user_ids):
    return [f"user-{index}" for index in range(user_ids)]


def test_update_group_members_accepts_a_list_exactly_at_the_limit(group, monkeypatch, limit):
    _set_members(group, monkeypatch, "user-0", "user-1")

    result = update_group_members(5, _set_list(LIMIT), "admin-a")

    assert result == {"group_id": 5, "added_count": 1, "removed_count": 0, "total_members": LIMIT}
    group.add.assert_called_once_with(5, "user-2", "admin-a")


def test_update_group_members_refuses_a_list_longer_than_the_limit_before_any_write(group, monkeypatch, limit):
    """A list above the limit can never become the member list, so nothing is added or removed."""
    _set_members(group, monkeypatch, "member-to-remove")

    with pytest.raises(TenantResourceLimitError) as exc_info:
        update_group_members(5, _set_list(LIMIT + 1), "admin-a")

    assert exc_info.value.resource == "group_members"
    assert (exc_info.value.limit, exc_info.value.current_count) == (LIMIT, LIMIT + 1)
    group.add.assert_not_called()
    group.remove.assert_not_called()


def test_update_group_members_counts_a_repeated_user_once(group, monkeypatch, limit):
    """Naming the same user twice does not use up two places."""
    _set_members(group, monkeypatch)

    result = update_group_members(5, ["user-0", "user-1", "user-0"], "admin-a")

    assert result["added_count"] == 2
    assert result["total_members"] == 2


def test_update_group_members_reports_the_group_when_an_oversized_list_names_a_missing_group(
        monkeypatch, limit):
    """The group is still looked up first: an unknown group is not found, whatever the list holds."""
    monkeypatch.setattr(f"{SERVICE}.get_user_tenant_by_user_id", lambda user_id: dict(ADMIN))
    monkeypatch.setattr(f"{SERVICE}.query_groups", lambda group_id: None)

    with pytest.raises(NotFoundException, match="Group 5 not found"):
        update_group_members(5, _set_list(LIMIT + 1), "admin-a")


def test_update_group_members_raises_when_the_group_fills_up_while_the_list_is_applied(group, monkeypatch, limit):
    """Another writer takes the last place after the check of the list.

    The limit reported by the member write is not swallowed: a smaller
    added_count would present a partial list as the requested result.
    """
    _set_members(group, monkeypatch, "member-to-remove")
    group.add.side_effect = group_member_limit_error(current_count=LIMIT, limit=LIMIT)

    with pytest.raises(TenantResourceLimitError):
        update_group_members(5, _set_list(LIMIT), "admin-a")

    group.remove.assert_not_called()


def test_update_group_members_still_logs_an_ordinary_failed_add(group, monkeypatch, limit):
    """A failure that is not the member limit keeps the existing behaviour of the endpoint."""
    _set_members(group, monkeypatch)
    group.add.side_effect = [group.add.return_value, NotFoundException("User gone")]

    result = update_group_members(5, ["user-0", "user-1"], "admin-a")

    assert result["added_count"] == 1


def test_add_user_to_groups_reports_the_member_limit_with_its_code_and_details(group, monkeypatch, limit):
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


def test_add_user_to_groups_keeps_an_ordinary_failure_as_a_plain_reason(group, monkeypatch, limit):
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
