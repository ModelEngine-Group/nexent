# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Database layer of replacing a whole member list: one transaction, judged by the requested list."""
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
LIMIT = 3


class _Column:
    """Column proxy that reports a comparison or an IN list as plain values."""

    def __init__(self, name):
        self.name = name

    def __eq__(self, other):
        return ("eq", self.name, other)

    def __hash__(self):
        return hash(self.name)

    def in_(self, values):
        return ("in", self.name, list(values))


class _Group:
    """Active group row carrying only the columns the replacement reads."""

    def __init__(self, group_id=5, tenant_id=TENANT):
        self.group_id = group_id
        self.tenant_id = tenant_id
        self.delete_flag = "N"


def _query(*, first=None, all_rows=None, update=0):
    """Build one session.query() result whose filter chain ends in first/all/update."""
    query = MagicMock()
    filtered = query.filter.return_value
    filtered.first.return_value = first
    filtered.all.return_value = all_rows if all_rows is not None else []
    filtered.update.return_value = update
    return query


def _replace_queries(group, current_user_ids, removed=0):
    """Queue the group lookup, the member read and the membership UPDATE of one replacement."""
    return [
        _query(first=group),
        _query(all_rows=[(user_id,) for user_id in current_user_ids]),
        _query(update=removed),
    ]


def _call_order(session):
    """Names of the calls made on the session itself, in order."""
    direct = {"query", "execute", "refresh", "add", "flush"}
    return [name for name, _, _ in session.mock_calls if name in direct]


@pytest.fixture
def db(monkeypatch):
    """One mock session, the recording membership model and a limit of three members."""
    session = MagicMock(name="session")
    owned = MagicMock(name="owned_session")
    owned.__enter__.return_value = session
    owned.__exit__.return_value = None
    requested_sessions = []
    created = []

    def _get_db_session(db_session=None):
        requested_sessions.append(db_session)
        return owned if db_session is None else nullcontext(db_session)

    class _Member:
        group_id = _Column("group_id")
        user_id = _Column("user_id")
        delete_flag = _Column("delete_flag")

        def __init__(self, **kwargs):
            created.append(kwargs)

    monkeypatch.setattr(group_db, "get_db_session", _get_db_session)
    monkeypatch.setattr(group_db, "TenantGroupInfo", MagicMock(name="TenantGroupInfo"))
    monkeypatch.setattr(group_db, "TenantGroupUser", _Member)
    monkeypatch.setattr(
        group_db, "get_config_snapshot", lambda: system_config_snapshot(MAX_GROUP_MEMBERS=LIMIT)
    )
    return SimpleNamespace(session=session, created=created, requested_sessions=requested_sessions)


def test_replace_group_members_writes_the_difference_in_one_transaction(db):
    """The members the list drops are ended and the members it adds are created by one transaction."""
    db.session.query.side_effect = _replace_queries(_Group(), ["u1", "u2"], removed=1)

    written = group_db.replace_group_members(5, ["u2", "u3"], operator_id="admin-a")

    assert written == {"added_count": 1, "removed_count": 1}
    assert db.requested_sessions == [None]
    assert db.created == [
        {"group_id": 5, "user_id": "u3", "created_by": "admin-a", "updated_by": "admin-a"}
    ]


def test_replace_group_members_reads_the_current_members_inside_the_tenant_lock(db):
    """The member read happens after the lock is held, so no other writer can change it in between."""
    db.session.query.side_effect = _replace_queries(_Group(), ["u1", "u2"], removed=1)

    group_db.replace_group_members(5, ["u2", "u3"], operator_id="admin-a")

    assert _call_order(db.session) == [
        "query", "execute", "refresh", "query", "query", "add", "flush",
    ]
    assert str(db.session.execute.call_args.args[0]) == LOCK_SQL
    assert db.session.execute.call_args.args[1] == {"lock_key": f"tenant-group-limit:{TENANT}"}


def test_replace_group_members_swaps_a_member_of_a_full_group(db):
    """A group that already holds the maximum can still exchange one member for another.

    The requested list is the outcome, so the limit is compared against its
    length and not against the member count the group holds at this moment.
    """
    db.session.query.side_effect = _replace_queries(_Group(), ["u1", "u2", "u3"], removed=1)

    written = group_db.replace_group_members(5, ["u1", "u2", "u4"], operator_id="admin-a")

    assert written == {"added_count": 1, "removed_count": 1}
    assert [row["user_id"] for row in db.created] == ["u4"]


def test_replace_group_members_refuses_a_list_longer_than_the_limit_before_any_write(db):
    """A list above the limit can never become the member list, so nothing is written."""
    db.session.query.side_effect = [_query(first=_Group())]

    with pytest.raises(TenantResourceLimitError) as exc_info:
        group_db.replace_group_members(5, ["u1", "u2", "u3", "u4"], operator_id="admin-a")

    assert exc_info.value.resource == "group_members"
    assert exc_info.value.scope == "group"
    assert (exc_info.value.limit, exc_info.value.current_count) == (LIMIT, LIMIT + 1)
    # The limit is judged before the members are read, so the UPDATE was never reached.
    assert db.session.query.call_count == 1
    db.session.add.assert_not_called()


def test_replace_group_members_reports_the_limit_in_the_shape_of_the_tenant_group_quota(db):
    """The refusal carries the standard resource-limit code and details for the frontend."""
    db.session.query.side_effect = [_query(first=_Group())]

    with pytest.raises(TenantResourceLimitError) as exc_info:
        group_db.replace_group_members(5, ["u1", "u2", "u3", "u4"])

    assert tenant_resource_limit_error_payload(exc_info.value) == {
        "code": "120104",
        "message": f"Group member limit reached: maximum {LIMIT} members per group",
        "details": {
            "resource": "group_members",
            "scope": "group",
            "limit": LIMIT,
            "current_count": LIMIT + 1,
        },
    }


def test_replace_group_members_counts_a_repeated_user_once(db):
    """Naming the same user twice does not use up two places."""
    db.session.query.side_effect = _replace_queries(_Group(), [], removed=0)

    written = group_db.replace_group_members(5, ["u1", "u2", "u1"], operator_id="admin-a")

    assert written == {"added_count": 2, "removed_count": 0}
    assert sorted(row["user_id"] for row in db.created) == ["u1", "u2"]


def test_replace_group_members_ends_only_the_memberships_the_list_drops(db):
    """The UPDATE selects the group, exactly the dropped users and the active rows."""
    update = _query(update=2)
    db.session.query.side_effect = [_query(first=_Group()), _query(all_rows=[("u1",), ("u2",), ("u3",)]), update]

    group_db.replace_group_members(5, ["u3"], operator_id="admin-a")

    group_filter, user_filter, flag_filter = update.filter.call_args.args
    assert group_filter == ("eq", "group_id", 5)
    # The dropped users come out of a set difference, so only their membership
    # of the selection matters, not their order.
    assert user_filter[0] == "in" and user_filter[1] == "user_id"
    assert sorted(user_filter[2]) == ["u1", "u2"]
    assert flag_filter == ("eq", "delete_flag", "N")
    update.filter.return_value.update.assert_called_once_with(
        {"delete_flag": "Y", "updated_by": "admin-a"}, synchronize_session=False
    )


def test_replace_group_members_writes_only_the_delete_flag_without_an_operator(db):
    update = _query(update=1)
    db.session.query.side_effect = [_query(first=_Group()), _query(all_rows=[("u1",)]), update]

    group_db.replace_group_members(5, [])

    update.filter.return_value.update.assert_called_once_with(
        {"delete_flag": "Y"}, synchronize_session=False
    )
    assert db.created == []


def test_replace_group_members_writes_nothing_when_the_list_already_matches(db):
    """A list that names exactly the current members opens no UPDATE and creates no row."""
    db.session.query.side_effect = [_query(first=_Group()), _query(all_rows=[("u1",), ("u2",)])]

    written = group_db.replace_group_members(5, ["u1", "u2"], operator_id="admin-a")

    assert written == {"added_count": 0, "removed_count": 0}
    assert db.session.query.call_count == 2
    db.session.add.assert_not_called()


def test_replace_group_members_missing_group_takes_no_lock_and_writes_nothing(db):
    """A group that does not exist is rejected before the tenant lock is taken."""
    db.session.query.side_effect = [_query(first=None)]

    with pytest.raises(NotFoundException, match="Group 5 not found"):
        group_db.replace_group_members(5, ["u1"])

    assert _call_order(db.session) == ["query"]
    db.session.add.assert_not_called()


def test_replace_group_members_reports_a_group_deleted_while_it_waited_for_the_lock(db):
    """The re-read after the lock sees the delete flag set by the previous lock holder."""
    db.session.query.side_effect = _replace_queries(_Group(), [])
    db.session.refresh.side_effect = lambda row: setattr(row, "delete_flag", "Y")

    with pytest.raises(NotFoundException, match="Group 5 not found"):
        group_db.replace_group_members(5, ["u1"])

    assert _call_order(db.session) == ["query", "execute", "refresh"]
    db.session.add.assert_not_called()


def test_replace_group_members_locks_the_tenant_of_the_group(db):
    """The lock follows the group's own tenant, which the caller does not name."""
    db.session.query.side_effect = _replace_queries(_Group(tenant_id="tenant-b"), [], removed=0)

    group_db.replace_group_members(5, ["u1"])

    assert db.session.execute.call_args.args[1] == {"lock_key": "tenant-group-limit:tenant-b"}
