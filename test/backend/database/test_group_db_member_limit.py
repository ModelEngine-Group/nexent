# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Member limit of one group at the database layer: counted inside the tenant lock."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from contracts.errors.exceptions import (
    NotFoundException,
    TenantResourceLimitError,
    tenant_resource_limit_error_payload,
)
from management.db.identity import group as group_db
from test.backend.configuration.helpers import system_config_snapshot

TENANT = "tenant-a"
LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtext(:lock_key))"
DEFAULT_LIMIT = 1000


class _Group:
    """Active group row carrying only the columns the member add reads."""

    def __init__(self, group_id=5, tenant_id=TENANT):
        self.group_id = group_id
        self.tenant_id = tenant_id
        self.delete_flag = "N"


def _query(*, first=None, count=0):
    """Build one session.query() result whose filter chain ends in first/count."""
    query = MagicMock()
    filtered = query.filter.return_value
    filtered.first.return_value = first
    filtered.count.return_value = count
    return query


def _add_queries(group, member_count):
    """Queue the group lookup and the member count of one member add."""
    return [_query(first=group), _query(count=member_count)]


@pytest.fixture
def db(monkeypatch):
    """One mock session for owned and borrowed transactions, the default limit and a membership double."""
    session = MagicMock(name="session")
    owned = MagicMock(name="owned_session")
    owned.__enter__.return_value = session
    owned.__exit__.return_value = None
    requested_sessions = []

    def _get_db_session(db_session=None):
        requested_sessions.append(db_session)
        return owned if db_session is None else nullcontext(db_session)

    monkeypatch.setattr(group_db, "get_db_session", _get_db_session)
    monkeypatch.setattr(group_db, "TenantGroupInfo", MagicMock(name="TenantGroupInfo"))
    membership = MagicMock(name="TenantGroupUser")
    membership.return_value.group_user_id = 42
    monkeypatch.setattr(group_db, "TenantGroupUser", membership)
    set_limit(monkeypatch, DEFAULT_LIMIT)
    return SimpleNamespace(session=session, membership=membership, requested_sessions=requested_sessions)


def set_limit(monkeypatch, limit):
    monkeypatch.setattr(
        group_db, "get_config_snapshot", lambda: system_config_snapshot(MAX_GROUP_MEMBERS=limit)
    )


def _calls(session):
    """Names of the session calls in order."""
    return ["session." + name for name, _, _ in session.mock_calls if "()" not in name]


def test_add_user_to_group_counts_the_members_inside_the_tenant_lock(db):
    """The member count is read after the tenant lock is held and right before the insert."""
    db.session.query.side_effect = _add_queries(_Group(), 999)

    assert group_db.add_user_to_group(5, "member-1000", created_by="admin-a") == 42

    assert _calls(db.session) == [
        "session.query", "session.execute", "session.refresh", "session.query", "session.add", "session.flush",
    ]
    assert str(db.session.execute.call_args.args[0]) == LOCK_SQL
    assert db.session.execute.call_args.args[1] == {"lock_key": f"tenant-group-limit:{TENANT}"}
    db.membership.assert_called_once_with(
        group_id=5, user_id="member-1000", created_by="admin-a", updated_by="admin-a"
    )


@pytest.mark.parametrize(
    "member_count, is_added",
    [
        pytest.param(0, True, id="first-member"),
        pytest.param(998, True, id="999th-member"),
        pytest.param(999, True, id="1000th-member-fills-the-group"),
        pytest.param(1000, False, id="1001st-member"),
        pytest.param(1500, False, id="group-left-over-the-lowered-limit"),
    ],
)
def test_add_user_to_group_allows_members_up_to_the_configured_limit(db, member_count, is_added):
    """The 1000th member of a group is added and the 1001st is refused."""
    db.session.query.side_effect = _add_queries(_Group(), member_count)

    if is_added:
        assert group_db.add_user_to_group(5, "member") == 42
        db.session.add.assert_called_once()
        return

    with pytest.raises(TenantResourceLimitError) as exc_info:
        group_db.add_user_to_group(5, "member")

    assert exc_info.value.resource == "group_members"
    assert exc_info.value.scope == "group"
    assert exc_info.value.limit == DEFAULT_LIMIT
    assert exc_info.value.current_count == member_count
    db.session.add.assert_not_called()


def test_add_user_to_group_reports_the_limit_in_the_shape_of_the_tenant_group_quota(db):
    """The refusal carries the standard resource-limit code and details for the frontend."""
    db.session.query.side_effect = _add_queries(_Group(), DEFAULT_LIMIT)

    with pytest.raises(TenantResourceLimitError) as exc_info:
        group_db.add_user_to_group(5, "member")

    assert tenant_resource_limit_error_payload(exc_info.value) == {
        "code": "120104",
        "message": "Group member limit reached: maximum 1000 members per group",
        "details": {
            "resource": "group_members",
            "scope": "group",
            "limit": DEFAULT_LIMIT,
            "current_count": DEFAULT_LIMIT,
        },
    }


def test_add_user_to_group_reads_the_limit_from_the_system_configuration(db, monkeypatch):
    """The limit is the configured value, not a number fixed in the code."""
    set_limit(monkeypatch, 2)
    db.session.query.side_effect = _add_queries(_Group(), 2)

    with pytest.raises(TenantResourceLimitError) as exc_info:
        group_db.add_user_to_group(5, "member")

    assert (exc_info.value.limit, exc_info.value.current_count) == (2, 2)


def test_add_user_to_group_missing_group_takes_no_lock_and_writes_nothing(db):
    """A group that does not exist is rejected before the tenant lock is taken."""
    db.session.query.side_effect = [_query(first=None)]

    with pytest.raises(NotFoundException, match="Group 5 not found"):
        group_db.add_user_to_group(5, "member")

    assert _calls(db.session) == ["session.query"]
    db.session.add.assert_not_called()


def test_add_user_to_group_reports_a_group_deleted_while_it_waited_for_the_lock(db):
    """The re-read after the lock sees the delete flag set by the previous lock holder."""
    db.session.query.side_effect = _add_queries(_Group(), 0)
    db.session.refresh.side_effect = lambda row: setattr(row, "delete_flag", "Y")

    with pytest.raises(NotFoundException, match="Group 5 not found"):
        group_db.add_user_to_group(5, "member")

    assert _calls(db.session) == ["session.query", "session.execute", "session.refresh"]
    db.session.add.assert_not_called()


def test_add_user_to_group_locks_the_tenant_of_the_group(db):
    """The lock follows the group's own tenant, which the caller does not name."""
    db.session.query.side_effect = _add_queries(_Group(tenant_id="tenant-b"), 0)

    group_db.add_user_to_group(5, "member")

    assert db.session.execute.call_args.args[1] == {"lock_key": "tenant-group-limit:tenant-b"}


