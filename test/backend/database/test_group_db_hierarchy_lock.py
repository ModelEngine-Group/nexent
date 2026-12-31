# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant-lock behaviour of group deletes and moves at the database layer."""
import importlib.machinery
import sys
import types
from contextlib import nullcontext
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

from contracts.errors.exceptions import NotFoundException, ValidationError  # noqa: E402
from management.db.identity import group as group_db  # noqa: E402

TENANT = "tenant-a"
LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtext(:lock_key))"


class _Row:
    """Active group row carrying only the columns the lock logic reads."""

    def __init__(self, group_id=5, tenant_id=TENANT, group_path="/5/", group_name="G"):
        self.group_id = group_id
        self.tenant_id = tenant_id
        self.group_path = group_path
        self.group_name = group_name
        self.parent_group_id = None
        self.delete_flag = "N"


def _query(*, first=None, count=0, update=0, rows=None):
    """Build one session.query() result whose filter chain ends in first/count/all/update."""
    query = MagicMock()
    filtered = query.filter.return_value
    filtered.filter.return_value = filtered
    filtered.first.return_value = first
    filtered.count.return_value = count
    filtered.update.return_value = update
    filtered.all.return_value = rows if rows is not None else []
    return query


@pytest.fixture
def models(monkeypatch):
    """Replace the ORM models with recording doubles so their SQLAlchemy calls show up."""
    group_model, member_model = MagicMock(name="TenantGroupInfo"), MagicMock(name="TenantGroupUser")
    monkeypatch.setattr(group_db, "TenantGroupInfo", group_model)
    monkeypatch.setattr(group_db, "TenantGroupUser", member_model)
    update = MagicMock()
    monkeypatch.setattr(group_db, "update", update)
    return SimpleNamespace(group=group_model, member=member_model, update=update)


@pytest.fixture
def db(monkeypatch):
    """Give the module one mock session, whether it owns or only borrows the transaction."""
    session = MagicMock(name="session")
    history = MagicMock(name="history")
    history.attach_mock(session, "session")
    owned = MagicMock(name="owned_session")
    owned.__enter__.return_value = session
    owned.__exit__.return_value = None
    requested_sessions = []

    def _get_db_session(db_session=None):
        requested_sessions.append(db_session)
        return owned if db_session is None else nullcontext(db_session)

    monkeypatch.setattr(group_db, "get_db_session", _get_db_session)
    session.scalar.return_value = TENANT
    revoke = MagicMock()
    monkeypatch.setattr(group_db, "delete_by_group", revoke)
    return SimpleNamespace(session=session, history=history, requested_sessions=requested_sessions, revoke=revoke)


def _top_level_calls(db):
    """Names of the session calls in order, without the chained filter()/count() details."""
    return [name for name, _, _ in db.history.mock_calls if "()" not in name]


# ──────────────────────────────────────────────────────────────────────────────
# remove_empty_group: child check, member check and delete inside the tenant lock
# ──────────────────────────────────────────────────────────────────────────────

def _assert_deleted_group(db, models, member_update, values):
    models.update.assert_called_once_with(models.group)
    statement = models.update.return_value.where.return_value
    statement.values.assert_called_once_with(**values)
    statement.values.return_value.returning.assert_called_once_with(models.group.tenant_id)
    db.session.scalar.assert_called_once_with(statement.values.return_value.returning.return_value)
    member_update.filter.return_value.update.assert_called_once_with(values, synchronize_session=False)
    db.revoke.assert_called_once_with(db.session, tenant_id=TENANT, group_id=5, actor_id=values.get("updated_by"))


def test_remove_empty_group_checks_and_deletes_in_one_locked_transaction(db, models):
    """An empty group is deleted after both counts, under the tenant lock, in one transaction."""
    child_query, member_query = _query(count=0), _query(count=0)
    member_update = _query(update=2)
    db.session.query.side_effect = [
        _query(first=_Row()), child_query, member_query, member_update,
    ]

    result = group_db.remove_empty_group(5, updated_by="admin-a")

    assert result == {"deleted": True, "child_count": 0, "member_count": 0}
    # The group is read for the lock key, the lock is taken, the row is re-read,
    # and only then are children and members counted and the rows soft-deleted.
    assert _top_level_calls(db) == [
        "session.query", "session.execute", "session.refresh",
        "session.query", "session.query", "session.scalar", "session.query",
    ]
    assert [call.args[0] for call in db.session.query.call_args_list] == [
        models.group, models.group, models.member, models.member,
    ]
    assert child_query.filter.return_value.count.call_count == 1
    assert member_query.filter.return_value.count.call_count == 1
    # The lock is the one every group write of the tenant takes.
    assert str(db.session.execute.call_args.args[0]) == LOCK_SQL
    assert db.session.execute.call_args.args[1] == {"lock_key": f"tenant-group-limit:{TENANT}"}
    # The delete borrows the locked transaction instead of opening a second one.
    assert len(db.requested_sessions) == 2
    assert db.requested_sessions[0] is None
    assert db.requested_sessions[1] is db.session
    _assert_deleted_group(db, models, member_update, {"delete_flag": "Y", "updated_by": "admin-a"})


def test_remove_empty_group_without_an_operator_sets_only_the_delete_flag(db, models):
    """No operator means the audit column is left to the database defaults."""
    member_update = _query(update=0)
    db.session.query.side_effect = [
        _query(first=_Row()), _query(count=0), _query(count=0), member_update,
    ]

    assert group_db.remove_empty_group(5) == {"deleted": True, "child_count": 0, "member_count": 0}

    _assert_deleted_group(db, models, member_update, {"delete_flag": "Y"})


def test_remove_empty_group_refuses_a_child_created_concurrently(db, models):
    """A child that appeared while the delete waited for the lock refuses the delete.

    Both counts are read after the lock is held, so the answer is the one
    committed by whichever writer held the lock before, never an older count,
    and the rejection reports children and members together.
    """
    db.session.query.side_effect = [_query(first=_Row()), _query(count=1), _query(count=2)]

    result = group_db.remove_empty_group(5, updated_by="admin-a")

    assert result == {"deleted": False, "child_count": 1, "member_count": 2}
    # Children and members are both counted under the lock, and nothing is written.
    assert _top_level_calls(db) == [
        "session.query", "session.execute", "session.refresh", "session.query", "session.query",
    ]
    for update_query in db.session.query.side_effect:
        update_query.filter.return_value.update.assert_not_called()


def test_remove_empty_group_refuses_members_counted_inside_the_lock(db, models):
    db.session.query.side_effect = [_query(first=_Row()), _query(count=0), _query(count=3)]

    result = group_db.remove_empty_group(5, updated_by="admin-a")

    assert result == {"deleted": False, "child_count": 0, "member_count": 3}
    assert _top_level_calls(db) == [
        "session.query", "session.execute", "session.refresh", "session.query", "session.query",
    ]


def test_remove_empty_group_missing_group_takes_no_lock(db, models):
    """A group that does not exist is rejected before the tenant lock is taken."""
    db.session.query.side_effect = [_query(first=None)]

    with pytest.raises(NotFoundException, match="Group 5 not found"):
        group_db.remove_empty_group(5)

    assert _top_level_calls(db) == ["session.query"]


def test_remove_empty_group_reports_a_group_deleted_while_it_waited_for_the_lock(db, models):
    """The re-read after the lock sees the delete flag set by the previous lock holder."""
    group = _Row()
    db.session.query.side_effect = [_query(first=group)]
    db.session.refresh.side_effect = lambda row: setattr(row, "delete_flag", "Y")

    with pytest.raises(NotFoundException, match="Group 5 not found"):
        group_db.remove_empty_group(5)

    assert _top_level_calls(db) == ["session.query", "session.execute", "session.refresh"]


def test_remove_empty_group_reports_a_group_removed_by_an_unlocked_writer(db, models):
    """A delete that matches no row means the group is gone, not that it is occupied."""
    db.session.query.side_effect = [
        _query(first=_Row()), _query(count=0), _query(count=0),
    ]
    db.session.scalar.return_value = None

    with pytest.raises(NotFoundException, match="Group 5 not found"):
        group_db.remove_empty_group(5)


def test_remove_group_still_owns_its_transaction_when_called_directly(db, models):
    """The tenant cascade keeps using remove_group, which opens its own transaction."""
    member_update = _query(update=1)
    db.session.query.side_effect = [member_update]

    assert group_db.remove_group(5, "system") is True

    assert db.requested_sessions == [None]
    db.session.execute.assert_not_called()
    _assert_deleted_group(db, models, member_update, {"delete_flag": "Y", "updated_by": "system"})


# ──────────────────────────────────────────────────────────────────────────────
# move_group_subtree: the row is re-read once the tenant lock is held
# ──────────────────────────────────────────────────────────────────────────────

def _move_queries(group, parent=None, updated=2):
    """Queue the lookups of a move in order: group, parent, sibling, subtree scan, UPDATE."""
    return [
        _query(first=group), _query(first=parent), _query(first=None),
        _query(), _query(update=updated),
    ]


def test_move_group_subtree_lock_precedes_the_reread_and_every_check(db, models):
    db.session.query.side_effect = _move_queries(_Row(), _Row(group_id=2, group_path="/2/"))

    group_db.move_group_subtree(5, 2, updated_by="admin-a")

    assert _top_level_calls(db) == [
        "session.query", "session.execute", "session.refresh",
        "session.query", "session.query", "session.query", "session.query",
    ]
    assert str(db.session.execute.call_args.args[0]) == LOCK_SQL
    assert db.session.execute.call_args.args[1] == {"lock_key": f"tenant-group-limit:{TENANT}"}


def test_move_group_subtree_uses_the_path_committed_before_the_lock(db, models):
    """The subtree prefix comes from the row read after the lock, not from the earlier snapshot.

    A concurrent move relocated this group while the call waited for the lock.
    Working from the earlier path would match no row and report a move that
    changed nothing.
    """
    group = _Row(group_path="/1/5/")
    db.session.refresh.side_effect = lambda row: setattr(row, "group_path", "/9/5/")
    db.session.query.side_effect = _move_queries(group, _Row(group_id=2, group_path="/2/"))

    result = group_db.move_group_subtree(5, 2, updated_by="admin-a")

    assert result == 2
    # One prefix for the subtree scan and the same one for the UPDATE.
    assert [call.args[0] for call in models.group.group_path.like.call_args_list] == ["/9/5/%", "/9/5/%"]


def test_move_group_subtree_cycle_check_sees_a_child_of_the_new_location(db, models):
    """A parent created under the group's new location is still the group's descendant.

    The earlier snapshot still places the group at its old path, where that
    parent does not appear below it. Deciding on that snapshot would let a
    group be moved under its own child.
    """
    group = _Row(group_path="/1/5/")
    db.session.refresh.side_effect = lambda row: setattr(row, "group_path", "/9/5/")
    child_of_new_location = _Row(group_id=99, group_path="/9/5/99/")
    db.session.query.side_effect = _move_queries(group, child_of_new_location)

    with pytest.raises(ValidationError, match="Cannot move a group under itself or its descendants"):
        group_db.move_group_subtree(5, 99, updated_by="admin-a")

    models.group.group_path.like.assert_not_called()
    for update_query in db.session.query.side_effect:
        update_query.filter.return_value.update.assert_not_called()


def test_move_group_subtree_reports_a_group_deleted_while_it_waited_for_the_lock(db, models):
    group = _Row()
    db.session.refresh.side_effect = lambda row: setattr(row, "delete_flag", "Y")
    db.session.query.side_effect = _move_queries(group)

    with pytest.raises(NotFoundException, match="Group 5 not found"):
        group_db.move_group_subtree(5, 2)

    assert _top_level_calls(db) == ["session.query", "session.execute", "session.refresh"]


def test_move_group_subtree_missing_group_takes_no_lock(db, models):
    db.session.query.side_effect = [_query(first=None)]

    with pytest.raises(NotFoundException, match="Group 5 not found"):
        group_db.move_group_subtree(5, 2)

    assert _top_level_calls(db) == ["session.query"]


# ──────────────────────────────────────────────────────────────────────────────
# remove_group_subtrees: the cascade collects its subtree under the tenant lock(s)
# ──────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def cascade(db, models, monkeypatch):
    """A cascade delete needs, besides the session and the models, a stand-in for or_().

    The path prefixes handed to or_() are recorded by the model double, which
    is not a column expression the real function can combine.
    """
    or_mock = MagicMock(name="or_")
    monkeypatch.setattr(group_db, "or_", or_mock)
    return SimpleNamespace(**vars(db), models=models, or_=or_mock)


def _cascade_queries(*root_reads, subtree=(), deleted=1, unbound=0):
    """Queue the root reads (one before and one after the lock), the subtree scan and the UPDATEs."""
    return [
        *(_query(rows=read) for read in root_reads),
        _query(rows=subtree), _query(update=deleted), _query(update=unbound),
    ]


def _lock_keys(db):
    return [call.args[1]["lock_key"] for call in db.session.execute.call_args_list]


def test_remove_group_subtrees_takes_the_tenant_lock_before_it_collects_the_subtree(cascade):
    """A cascade delete holds the tenant lock while it decides which rows to delete."""
    root, child = _Row(), _Row(group_id=12, group_path="/5/12/")
    cascade.session.query.side_effect = _cascade_queries(
        [root], [root], subtree=[root, child], deleted=2, unbound=3
    )

    result = group_db.remove_group_subtrees([5], updated_by="admin-a")

    assert result == {"deleted_group_ids": [5, 12], "deleted_count": 2, "unbound_member_count": 3}
    # Roots are read for the lock key, the tenant is locked, the roots are read
    # again, and only then is the subtree collected and written.
    assert _top_level_calls(cascade) == [
        "session.query", "session.execute", "session.query", "session.query", "session.query", "session.query",
    ]
    lock = cascade.session.execute.call_args
    assert str(lock.args[0]) == LOCK_SQL
    assert lock.args[1] == {"lock_key": f"tenant-group-limit:{TENANT}"}


def test_remove_group_subtrees_collects_the_subtree_committed_before_the_lock(cascade):
    """The root paths come from the read after the lock, not from the earlier snapshot.

    A concurrent move relocated the root while the cascade waited for the lock.
    Collecting by the earlier path would match none of its descendants and
    leave them active below a deleted parent.
    """
    stale = _Row(group_path="/1/5/")
    committed = _Row(group_path="/9/5/")
    child = _Row(group_id=12, group_path="/9/5/12/")
    cascade.session.query.side_effect = _cascade_queries([stale], [committed], subtree=[committed, child])

    result = group_db.remove_group_subtrees([5])

    assert result["deleted_group_ids"] == [5, 12]
    assert [call.args[0] for call in cascade.models.group.group_path.like.call_args_list] == ["/9/5/%"]


def test_remove_group_subtrees_skips_a_root_deleted_while_it_waited_for_the_lock(cascade):
    """A root that the previous lock holder deleted is no longer written; the others still are."""
    deleted_elsewhere, kept = _Row(), _Row(group_id=7, group_path="/7/")
    cascade.session.query.side_effect = _cascade_queries(
        [deleted_elsewhere, kept], [kept], subtree=[kept], unbound=2
    )

    result = group_db.remove_group_subtrees([5, 7])

    assert result == {"deleted_group_ids": [7], "deleted_count": 1, "unbound_member_count": 2}
    # The root lookups name both requested IDs; the subtree collection is a
    # pure path-prefix filter (each root's path starts with itself, so the
    # roots are already included); the writes name only the root that was
    # still active once the lock was held.
    requested = [call.args[0] for call in cascade.models.group.group_id.in_.call_args_list]
    assert requested == [[5, 7], [5, 7], [7]]
    assert cascade.models.member.group_id.in_.call_args.args[0] == [7]


def test_remove_group_subtrees_reports_roots_deleted_while_it_waited_for_the_lock(cascade):
    """Nothing is written when the previous lock holder deleted every requested root."""
    cascade.session.query.side_effect = _cascade_queries([_Row()], [])

    with pytest.raises(NotFoundException, match="None of the requested groups were found"):
        group_db.remove_group_subtrees([5])

    assert _top_level_calls(cascade) == ["session.query", "session.execute", "session.query"]
    for query in cascade.session.query.side_effect:
        query.filter.return_value.update.assert_not_called()


def test_remove_group_subtrees_locks_every_tenant_of_the_selection_in_one_order(cascade):
    """An SU selection may span tenants: each is locked, always from the lowest tenant ID up.

    Two selections that share tenants lock them in the same order whatever
    order the IDs were requested in, so neither can wait on the other.
    """
    foreign = _Row(group_id=5, tenant_id="tenant-b")
    own = _Row(group_id=7, tenant_id="tenant-a")
    cascade.session.query.side_effect = _cascade_queries([foreign, own], [own, foreign], subtree=[foreign, own])

    group_db.remove_group_subtrees([5, 7])

    assert _lock_keys(cascade) == ["tenant-group-limit:tenant-a", "tenant-group-limit:tenant-b"]
    assert {(c.kwargs["tenant_id"], c.kwargs["group_id"]) for c in cascade.revoke.call_args_list} == {
        ("tenant-b", 5), ("tenant-a", 7),
    }
    # One transaction covers every tenant, so the cascade stays all-or-nothing.
    assert len(cascade.requested_sessions) == 1


def test_remove_group_subtrees_keeps_one_transaction_for_a_single_tenant(cascade):
    cascade.session.query.side_effect = _cascade_queries([_Row()], [_Row()], subtree=[_Row()])

    group_db.remove_group_subtrees([5])

    assert _lock_keys(cascade) == [f"tenant-group-limit:{TENANT}"]
    assert len(cascade.requested_sessions) == 1


def test_remove_group_subtrees_with_no_active_root_takes_no_lock(cascade):
    """A selection without a single active group is rejected before any tenant is locked."""
    cascade.session.query.side_effect = [_query(rows=[])]

    with pytest.raises(NotFoundException, match="None of the requested groups were found"):
        group_db.remove_group_subtrees([999])

    assert _top_level_calls(cascade) == ["session.query"]


# ──────────────────────────────────────────────────────────────────────────────
# remove_group_subtrees: the confirmed scope is re-validated under the tenant lock
# ──────────────────────────────────────────────────────────────────────────────

def test_remove_group_subtrees_refuses_a_changed_group_set(cascade):
    """Equal counts but a different group set is a scope change: refuse, write nothing.

    Moving an empty child out and another empty child in leaves the descendant
    and binding counts identical while the actual deletion set differs; the
    confirmed group IDs catch what the two numbers cannot.
    """
    root, child = _Row(), _Row(group_id=12, group_path="/5/12/")
    cascade.session.query.side_effect = [
        _query(rows=[root]), _query(rows=[root]),
        _query(rows=[root, child]), _query(count=3),
    ]

    with pytest.raises(ValidationError) as excinfo:
        group_db.remove_group_subtrees([5], expected_group_ids=[5])

    payload = excinfo.value.payload
    assert payload["reason"] == "SCOPE_CHANGED"
    assert payload["group_ids"] == [5, 12]
    assert payload["member_binding_count"] == 3
    for query in cascade.session.query.side_effect:
        query.filter.return_value.update.assert_not_called()


def test_remove_group_subtrees_refuses_a_changed_binding_count(cascade):
    root = _Row()
    cascade.session.query.side_effect = [
        _query(rows=[root]), _query(rows=[root]),
        _query(rows=[root]), _query(count=3),
    ]

    with pytest.raises(ValidationError) as excinfo:
        group_db.remove_group_subtrees([5], expected_member_binding_count=5)

    payload = excinfo.value.payload
    assert payload["reason"] == "SCOPE_CHANGED"
    assert payload["group_ids"] == [5]
    assert payload["member_binding_count"] == 3
    for query in cascade.session.query.side_effect:
        query.filter.return_value.update.assert_not_called()


def test_remove_group_subtrees_refuses_when_only_the_binding_count_changed(cascade):
    """The group set can match while the binding count drifted: still refuse."""
    root = _Row()
    cascade.session.query.side_effect = [
        _query(rows=[root]), _query(rows=[root]),
        _query(rows=[root]), _query(count=4),
    ]

    with pytest.raises(ValidationError) as excinfo:
        group_db.remove_group_subtrees([5], expected_group_ids=[5], expected_member_binding_count=3)

    assert excinfo.value.payload["reason"] == "SCOPE_CHANGED"
    assert excinfo.value.payload["member_binding_count"] == 4
    for query in cascade.session.query.side_effect:
        query.filter.return_value.update.assert_not_called()


def test_remove_group_subtrees_accepts_a_matching_confirmed_scope(cascade):
    root, child = _Row(), _Row(group_id=12, group_path="/5/12/")
    cascade.session.query.side_effect = [
        _query(rows=[root]), _query(rows=[root]),
        _query(rows=[root, child]), _query(count=3),
        _query(update=2), _query(update=3),
    ]

    result = group_db.remove_group_subtrees(
        [5], expected_group_ids=[5, 12], expected_member_binding_count=3
    )

    assert result == {"deleted_group_ids": [5, 12], "deleted_count": 2, "unbound_member_count": 3}


def test_remove_group_subtrees_matching_group_ids_alone_skips_the_binding_count(cascade):
    """The group-set check is order-independent and adds no COUNT query on its own."""
    root, child = _Row(), _Row(group_id=12, group_path="/5/12/")
    cascade.session.query.side_effect = _cascade_queries(
        [root], [root], subtree=[root, child], deleted=2, unbound=3
    )

    result = group_db.remove_group_subtrees([5], expected_group_ids=[12, 5])

    assert result["deleted_group_ids"] == [5, 12]
    # Roots read twice, subtree scan, two UPDATEs: no extra binding-count SELECT.
    assert _top_level_calls(cascade) == [
        "session.query", "session.execute", "session.query", "session.query", "session.query", "session.query",
    ]
