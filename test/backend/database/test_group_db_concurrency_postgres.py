# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Group writes of one tenant against real PostgreSQL transactions.

The other database tests of the tenant lock record the order of calls on a
mock session. These tests run the same functions on a real server, which is
the only way to show that a second writer really waits for the advisory lock
and then reads what the first one committed.

Opt in with RUN_POSTGRES_INTEGRATION=1 and the POSTGRES_* variables of a
disposable server. Each test creates a database of its own there and drops it
afterwards, so no existing database is read or changed.
"""
import os
import threading
import uuid
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace

import pytest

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


def _connection_settings(dbname):
    return {
        "host": os.environ["POSTGRES_HOST"],
        "port": os.environ["POSTGRES_PORT"],
        "user": os.environ["POSTGRES_USER"],
        "password": os.environ.get("NEXENT_POSTGRES_PASSWORD"),
        "dbname": dbname,
    }


def _sql(statement):
    from sqlalchemy import text

    return text(statement)


@pytest.fixture
def database(monkeypatch):
    """A scratch database holding the two group tables, with the module's sessions bound to it."""
    import psycopg2  # Only the opted-in tests need the driver
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from management.db.identity import group as group_db
    from test.backend.configuration.helpers import system_config_snapshot

    scratch_name = f"nexent_group_lock_ut_{uuid.uuid4().hex[:12]}"
    admin = psycopg2.connect(**_connection_settings(os.environ["POSTGRES_DB"]))
    admin.autocommit = True
    try:
        with admin.cursor() as cursor:
            cursor.execute(f'CREATE DATABASE "{scratch_name}"')
        engine = create_engine("postgresql+psycopg2://", connect_args=_connection_settings(scratch_name))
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
    finally:
        with admin.cursor() as cursor:
            cursor.execute(f'DROP DATABASE IF EXISTS "{scratch_name}"')
        admin.close()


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


def _rows(database, statement, **params):
    with database.engine.connect() as connection:
        return connection.execute(_sql(statement), params).all()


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


def test_cascade_delete_removes_a_child_created_by_the_previous_lock_holder(database):
    """A child created under a root while a cascade delete of that root is waiting is deleted with it.

    The creator holds the tenant lock until its transaction commits. The
    cascade must wait for that lock and collect the subtree afterwards, so
    the child is part of what it deletes instead of outliving its parent.
    """
    from management.db.identity import group as group_db

    _seed_group(database, 5, "/5/")
    lock_held, release = threading.Event(), threading.Event()
    outcome = {}

    def create_child():
        # add_group takes the tenant lock on this session and keeps it until
        # the transaction ends, exactly as a create request in flight would.
        with database.session() as session:
            outcome["child_id"] = group_db.add_group(
                TENANT, "Child", created_by="admin-b", parent_group_id=5, db_session=session
            )
            lock_held.set()
            assert release.wait(JOIN_TIMEOUT_SECONDS), "the create was never released"

    def cascade_delete():
        outcome["result"] = group_db.remove_group_subtrees([5], updated_by="admin-a")

    creator = _Worker("create-child", create_child)
    creator.start()
    assert lock_held.wait(JOIN_TIMEOUT_SECONDS), "the create never reached its lock"

    deleter = _Worker("cascade-delete", cascade_delete)
    deleter.start()
    # While the create holds the lock the cascade cannot have finished.
    deleter.join(WAIT_FOR_LOCK_SECONDS)
    assert deleter.is_alive(), "the cascade deleted without waiting for the tenant lock"
    release.set()
    creator.finish()
    deleter.finish()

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
    lock_held, release = threading.Event(), threading.Event()

    def hold_the_other_tenant_lock():
        with database.session() as session:
            session.execute(
                _sql("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                {"lock_key": f"tenant-group-limit:{OTHER_TENANT}"},
            )
            lock_held.set()
            assert release.wait(JOIN_TIMEOUT_SECONDS), "the other tenant's writer was never released"

    holder = _Worker("other-tenant-writer", hold_the_other_tenant_lock)
    holder.start()
    assert lock_held.wait(JOIN_TIMEOUT_SECONDS), "the other tenant's writer never took its lock"

    deleter = _Worker("cascade-delete", lambda: group_db.remove_group_subtrees([5]))
    deleter.start()
    try:
        deleter.join(WAIT_FOR_LOCK_SECONDS * 5)
        assert not deleter.is_alive(), "the cascade waited for the lock of another tenant"
    finally:
        release.set()
        holder.finish()
        deleter.finish()

    assert _rows(database, "SELECT delete_flag FROM nexent.tenant_group_info_t WHERE group_id = 5") == [("Y",)]
