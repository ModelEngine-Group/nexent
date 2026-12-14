# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Group writes of one tenant against real PostgreSQL transactions.

The other database tests of the tenant lock record the order of calls on a
mock session. These tests run the same functions on a real server, which is
the only way to show that a second writer really waits for the advisory lock
and then reads what the first one committed.

Opt in with RUN_POSTGRES_INTEGRATION=1 and the POSTGRES_* variables of a
disposable server. Each test uses a scratch database of its own.
"""
import os
import threading
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace

import pytest

from test.backend.database.postgres_scratch import scratch_database

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_POSTGRES_INTEGRATION") != "1",
    reason="set RUN_POSTGRES_INTEGRATION=1 with local PostgreSQL env",
)

TENANT = "tenant-a"
OTHER_TENANT = "tenant-b"
# How long a writer that must block is given before the test checks that it
# is still waiting, and how long any thread may take to finish.
WAIT_FOR_LOCK_SECONDS = 1.0
JOIN_TIMEOUT_SECONDS = 15


@pytest.fixture
def database(monkeypatch):
    """A scratch database holding the two group tables, with the module's sessions bound to it."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from management.db.identity import group as group_db
    from test.backend.configuration.helpers import system_config_snapshot

    with scratch_database("nexent_group_lock") as settings:
        engine = create_engine("postgresql+psycopg2://", connect_args=settings)
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE SCHEMA nexent")
        group_db.TenantGroupInfo.__table__.create(engine)
        group_db.TenantGroupUser.__table__.create(engine)
        factory = sessionmaker(bind=engine)

        @contextmanager
        def owned_session():
            """Mirror get_db_session(): commit on success, roll back on failure."""
            session = factory()
            try:
                yield session
                session.commit()
            except Exception:
                session.rollback()
                raise
            finally:
                session.close()

        # The limit reads come from the shared snapshot instead of a running
        # configuration service.
        monkeypatch.setattr(group_db, "get_config_snapshot", system_config_snapshot)
        monkeypatch.setattr(
            group_db,
            "get_db_session",
            lambda db_session=None: nullcontext(db_session) if db_session is not None else owned_session(),
        )
        yield SimpleNamespace(session=owned_session, engine=engine)
        engine.dispose()


def _sql(statement):
    from sqlalchemy import text

    return text(statement)


def _seed_group(database, group_id, group_path, tenant_id=TENANT):
    """Insert one active group row with an explicit ID."""
    with database.session() as session:
        session.execute(
            _sql(
                "INSERT INTO nexent.tenant_group_info_t (group_id, tenant_id, group_name, group_path, "
                "created_by, updated_by, delete_flag) "
                "VALUES (:group_id, :tenant_id, :group_name, :group_path, 'seed', 'seed', 'N')"
            ),
            {"group_id": group_id, "tenant_id": tenant_id, "group_name": f"G{group_id}", "group_path": group_path},
        )


def _seed_members(database, group_id, user_ids):
    """Insert active membership rows of one group."""
    from management.db.identity import group as group_db

    with database.session() as session:
        session.add_all(
            group_db.TenantGroupUser(group_id=group_id, user_id=user_id, created_by="seed", updated_by="seed")
            for user_id in user_ids
        )


def _rows(database, statement):
    with database.engine.connect() as connection:
        return connection.execute(_sql(statement)).all()


def _set_member_limit(monkeypatch, limit):
    from management.db.identity import group as group_db
    from test.backend.configuration.helpers import system_config_snapshot

    monkeypatch.setattr(
        group_db, "get_config_snapshot", lambda: system_config_snapshot(MAX_GROUP_MEMBERS=limit)
    )


class _Worker(threading.Thread):
    """Thread that hands its function's error to the test instead of losing it."""

    def __init__(self, name, target):
        super().__init__(name=name)
        self._target = target
        self.error = None

    def run(self):
        try:
            self._target()
        except BaseException as error:  # noqa: BLE001 - re-raised in the test
            self.error = error

    def finish(self):
        self.join(JOIN_TIMEOUT_SECONDS)
        assert not self.is_alive(), f"{self.name} did not finish"
        if self.error is not None:
            raise self.error


def _run_while_the_lock_is_held(holder, waiter):
    """Start a writer that holds the tenant lock, then one that needs it.

    The holder opens its transaction, calls lock_held.set() and must then call
    the hold() it is given, which returns once the test releases the lock. The
    waiter is started after lock_held is set. The function returns once the
    waiter has been given a moment to finish on its own.
    """
    lock_held, release = threading.Event(), threading.Event()
    state = SimpleNamespace(release=release)

    def hold():
        assert release.wait(JOIN_TIMEOUT_SECONDS), "the lock holder was never released"

    holder_thread = _Worker("lock-holder", lambda: holder(lock_held, hold))
    holder_thread.start()
    assert lock_held.wait(JOIN_TIMEOUT_SECONDS), "the lock holder never reached the lock"

    waiter_thread = _Worker("lock-waiter", waiter)
    waiter_thread.start()
    waiter_thread.join(WAIT_FOR_LOCK_SECONDS)
    state.holder, state.waiter = holder_thread, waiter_thread
    return state


def _finish(state):
    state.release.set()
    state.holder.finish()
    state.waiter.finish()


def test_cascade_delete_removes_a_child_created_by_the_previous_lock_holder(database):
    """A child created under a root while a cascade delete of that root is waiting is deleted with it.

    The creator holds the tenant lock until its transaction commits. The
    cascade must wait for that lock and collect the subtree afterwards, so
    the child is part of what it deletes instead of outliving its parent.
    """
    from management.db.identity import group as group_db

    _seed_group(database, 5, "/5/")
    outcome = {}

    def create_child(lock_held, hold):
        # add_group takes the tenant lock on this session and keeps it until
        # the transaction ends, exactly as a create request in flight would.
        with database.session() as session:
            outcome["child_id"] = group_db.add_group(
                TENANT, "Child", created_by="admin-b", parent_group_id=5, db_session=session
            )
            lock_held.set()
            hold()

    def cascade_delete():
        outcome["result"] = group_db.remove_group_subtrees([5], updated_by="admin-a")

    state = _run_while_the_lock_is_held(create_child, cascade_delete)
    assert state.waiter.is_alive(), "the cascade deleted without waiting for the tenant lock"
    _finish(state)

    assert outcome["result"]["deleted_group_ids"] == [5, outcome["child_id"]]
    assert outcome["result"]["deleted_count"] == 2
    assert _rows(database, "SELECT group_id FROM nexent.tenant_group_info_t WHERE delete_flag = 'N'") == []


def test_cascade_delete_does_not_wait_for_the_lock_of_another_tenant(database):
    """The lock is keyed by tenant: a writer of another tenant does not delay a cascade.

    A writer of tenant B holds the lock of that tenant with an open
    transaction. A cascade delete in tenant A must finish without waiting.
    """
    from management.db.identity import group as group_db

    _seed_group(database, 5, "/5/")

    def hold_the_other_tenant_lock(lock_held, hold):
        with database.session() as session:
            session.execute(
                _sql("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                {"lock_key": f"tenant-group-limit:{OTHER_TENANT}"},
            )
            lock_held.set()
            hold()

    state = _run_while_the_lock_is_held(hold_the_other_tenant_lock, lambda: group_db.remove_group_subtrees([5]))
    try:
        state.waiter.join(WAIT_FOR_LOCK_SECONDS * 5)
        assert not state.waiter.is_alive(), "the cascade waited for the lock of another tenant"
    finally:
        _finish(state)

    assert _rows(database, "SELECT delete_flag FROM nexent.tenant_group_info_t WHERE group_id = 5") == [("Y",)]


def test_member_added_while_a_cascade_delete_waits_is_unbound_with_the_group(database):
    """A member whose add is in flight when the group is cascade-deleted is not left on the deleted group.

    The add holds the tenant lock until it commits, so the cascade waits and
    then removes the membership together with the group.
    """
    from management.db.identity import group as group_db

    _seed_group(database, 5, "/5/")
    outcome = {}

    def add_member(lock_held, hold):
        with database.session() as session:
            group_db.add_user_to_group(5, "member-1", created_by="admin-b", db_session=session)
            lock_held.set()
            hold()

    def cascade_delete():
        outcome["result"] = group_db.remove_group_subtrees([5])

    state = _run_while_the_lock_is_held(add_member, cascade_delete)
    assert state.waiter.is_alive(), "the cascade deleted while a member was still being added"
    _finish(state)

    assert outcome["result"]["unbound_member_count"] == 1
    assert _rows(database, "SELECT delete_flag FROM nexent.tenant_group_user_t WHERE user_id = 'member-1'") == [("Y",)]


def test_concurrent_member_adds_cannot_exceed_the_group_member_limit(database, monkeypatch):
    """Two requests for the last free place of a group cannot both take it.

    The member count is read inside the tenant lock, so the second request
    sees the member the first one committed and is refused. Without the lock
    both would count the same members and the group would end above its limit.
    """
    from contracts.errors.exceptions import TenantResourceLimitError
    from management.db.identity import group as group_db

    _set_member_limit(monkeypatch, 3)
    _seed_group(database, 5, "/5/")
    _seed_members(database, 5, ["member-1", "member-2"])
    both_started = threading.Barrier(2)
    outcomes = {}

    def add(member_id):
        both_started.wait(JOIN_TIMEOUT_SECONDS)
        try:
            with database.session() as session:
                outcomes[member_id] = group_db.add_user_to_group(5, member_id, created_by="admin", db_session=session)
        except TenantResourceLimitError as error:
            outcomes[member_id] = error

    threads = [_Worker(member_id, lambda member_id=member_id: add(member_id)) for member_id in ("member-3", "member-4")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.finish()

    refused = [result for result in outcomes.values() if isinstance(result, TenantResourceLimitError)]
    assert len([result for result in outcomes.values() if isinstance(result, int)]) == 1
    assert len(refused) == 1
    assert (refused[0].limit, refused[0].current_count) == (3, 3)
    assert _rows(database, "SELECT count(*) FROM nexent.tenant_group_user_t WHERE delete_flag = 'N'") == [(3,)]

