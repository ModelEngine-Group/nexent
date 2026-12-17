# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex

from infrastructure.rdb import automation_execution, automation_proposal_store
from management.db.automation import repository as agent_automation_db
from management.db.models import AgentAutomationProposal, AgentAutomationRun, AgentAutomationTask

AGENT_AUTOMATION_MIGRATION = Path("deploy/sql/migrations/v2.4_merged_migrations.sql")
AGENT_AUTOMATION_TOOL_MIGRATION = AGENT_AUTOMATION_MIGRATION


class _FakeRow:
    def __init__(self, payload):
        self._mapping = payload


class _FakeResult:
    def fetchall(self):
        return [_FakeRow({"task_id": 1, "lock_owner": "scheduler-a"})]


class _FakeSession:
    def __init__(self):
        self.statement = None
        self.params = None

    def execute(self, statement, params=None):
        self.statement = str(statement)
        self.params = params
        return _FakeResult()


class _FakeScalarRows:
    def scalars(self):
        return self

    def all(self):
        return []


class _RecordingResult:
    def __init__(self, payload=None, rows=None, rowcount=1):
        self.payload = payload
        self.rows = rows if rows is not None else []
        self.rowcount = rowcount

    def scalar_one(self):
        return self.payload

    def scalar_one_or_none(self):
        return self.payload

    def scalars(self):
        return self

    def all(self):
        return self.rows

    def mappings(self):
        return self.rows

    def fetchall(self):
        return self.rows


class _RecordingSession:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def execute(self, statement, params=None):
        self.calls.append((statement, params))
        return self.result


def _install_recording_session(monkeypatch, result):
    session = _RecordingSession(result)

    @contextmanager
    def fake_get_db_session(db_session=None):
        yield db_session if db_session is not None else session

    monkeypatch.setattr(agent_automation_db, "get_db_session", fake_get_db_session)
    monkeypatch.setattr(agent_automation_db, "as_dict", lambda value: value)
    monkeypatch.setattr(automation_execution, "get_db_session", fake_get_db_session)
    monkeypatch.setattr(automation_execution, "as_dict", lambda value: value)
    monkeypatch.setattr(automation_proposal_store, "get_db_session", fake_get_db_session)
    monkeypatch.setattr(automation_proposal_store, "as_dict", lambda value: value)
    return session


def test_background_runtime_lookup_keeps_conversation_tenant_and_user_scope(monkeypatch):
    expected = {"run_id": 5, "runtime_run_id": "a" * 32}
    session = _install_recording_session(monkeypatch, _RecordingResult(payload=expected))
    assert agent_automation_db.get_run_by_runtime_id("a" * 32, "tenant", "actor", conversation_id=42) == expected
    query = session.calls[0][0]
    assert query.compile().params == {
        "runtime_run_id_1": "a" * 32, "tenant_id_1": "tenant", "user_id_1": "actor",
        "conversation_id_1": 42, "delete_flag_1": "N",
    }


def test_list_tasks_filters_by_owner_status_and_literal_title_search(monkeypatch):
    class ListSession(_FakeSession):
        def execute(self, statement, params=None):
            self.statement = statement
            self.params = params
            return _FakeScalarRows()

    fake_session = ListSession()

    @contextmanager
    def fake_get_db_session():
        yield fake_session

    monkeypatch.setattr(agent_automation_db, "get_db_session", fake_get_db_session)

    tasks = agent_automation_db.list_tasks(
        "tenant-1",
        "user-1",
        status="ACTIVE",
        search="  100%_天气  ",
    )

    compiled = fake_session.statement.compile()
    statement = str(fake_session.statement)
    assert tasks == []
    assert "tenant_id" in statement
    assert "user_id" in statement
    assert "status" in statement
    assert "lower" in statement
    assert "LIKE" in statement
    assert "ESCAPE" in statement
    assert r"%100\%\_天气%" in compiled.params.values()


def test_list_tasks_paginated_counts_and_applies_offset(monkeypatch):
    class CountResult:
        def scalar_one(self):
            return 23

    class RowsResult:
        def scalars(self):
            return self

        def all(self):
            return [{"task_id": 21}]

    class PaginatedSession(_FakeSession):
        def __init__(self):
            super().__init__()
            self.statements = []

        def execute(self, statement, params=None):
            self.statements.append(statement)
            return CountResult() if len(self.statements) == 1 else RowsResult()

    fake_session = PaginatedSession()

    @contextmanager
    def fake_get_db_session():
        yield fake_session

    monkeypatch.setattr(agent_automation_db, "get_db_session", fake_get_db_session)
    monkeypatch.setattr(agent_automation_db, "as_dict", lambda value: value)

    result = agent_automation_db.list_tasks_paginated("tenant", "user", "ACTIVE", None, page=3, page_size=10)

    assert result == {
        "items": [{"task_id": 21}],
        "total": 23,
        "page": 3,
        "page_size": 10,
    }
    assert "count" in str(fake_session.statements[0]).lower()
    assert "LIMIT" in str(fake_session.statements[1])
    assert "OFFSET" in str(fake_session.statements[1])


def test_claim_due_tasks_uses_db_lease_and_skip_locked(monkeypatch):
    fake_session = _FakeSession()

    @contextmanager
    def fake_get_db_session():
        yield fake_session

    monkeypatch.setattr(agent_automation_db, "get_db_session", fake_get_db_session)

    claimed = agent_automation_db.claim_due_tasks(
        instance_id="scheduler-a",
        batch_size=2,
        lease_seconds=120,
    )

    assert claimed == [{"task_id": 1, "lock_owner": "scheduler-a"}]
    assert "FOR UPDATE SKIP LOCKED" in fake_session.statement
    assert "lock_until = now() + (:lease_seconds * interval '1 second')" in fake_session.statement
    assert "AUTOMATION_LEASE_EXPIRED" in fake_session.statement
    assert "run.status IN ('QUEUED', 'RUNNING')" in fake_session.statement
    assert fake_session.params == {
        "instance_id": "scheduler-a",
        "batch_size": 2,
        "lease_seconds": 120,
    }


def test_get_active_run_task_ids_filters_owner_and_active_statuses(monkeypatch):
    class ScalarRows:
        def scalars(self):
            return self

        def all(self):
            return [1, 3]

    class ActiveRunSession(_FakeSession):
        def execute(self, statement, params=None):
            self.statement = statement
            return ScalarRows()

    fake_session = ActiveRunSession()

    @contextmanager
    def fake_get_db_session():
        yield fake_session

    monkeypatch.setattr(agent_automation_db, "get_db_session", fake_get_db_session)

    task_ids = agent_automation_db.get_active_run_task_ids([1, 2, 3], "tenant", "user")
    statement = str(fake_session.statement)

    assert task_ids == {1, 3}
    assert "tenant_id" in statement
    assert "user_id" in statement
    assert "status" in statement
    assert "delete_flag" in statement


@pytest.mark.parametrize("matched", [True, False])
@pytest.mark.parametrize("operation", ["renew", "missed_fire"])
def test_lease_writes_check_database_clock_after_lock(monkeypatch, operation, matched):
    payload = {"task_id": 1, "lock_owner": None}
    row = (1 if operation == "renew" else payload) if matched else None
    session = _install_recording_session(monkeypatch, _RecordingResult(payload=row))

    if operation == "renew":
        assert agent_automation_db.renew_task_lock(1, "scheduler-a", 120) is matched
    else:
        result = agent_automation_db.update_task_if_lock_owner(
            1, "tenant", "user", "scheduler-a", {"lock_owner": None},
        )
        assert result == (payload if matched else None)

    (statement, _), = session.calls
    compiled = statement.compile(dialect=postgresql.dialect())
    locked_scan, write = str(compiled).split("UPDATE ", 1)
    assert "AS MATERIALIZED" in locked_scan and "FOR UPDATE" in locked_scan
    assert "clock_timestamp()" not in locked_scan
    assert "locked_task.lock_until > clock_timestamp()" in write
    assert compiled.params["task_id_1"] == 1 and compiled.params["lock_owner_1"] == "scheduler-a"
    assert compiled.params["delete_flag_1"] == "N"
    if operation == "renew":
        assert compiled.params["status_1"] == "ACTIVE"
        assert "lock_until=(clock_timestamp() +" in write
        assert timedelta(seconds=120) in compiled.params.values()
    else:
        assert compiled.params["tenant_id_1"] == "tenant" and compiled.params["user_id_1"] == "user"


def test_conversation_unique_active_index_exists_in_orm_and_sql():
    index_names = {index.name for index in AgentAutomationTask.__table__.indexes}
    assert "uq_agent_automation_conversation_active" in index_names

    unique_index = next(
        index for index in AgentAutomationTask.__table__.indexes
        if index.name == "uq_agent_automation_conversation_active"
    )
    assert unique_index.unique is True
    assert "status <> 'DELETED'" in str(unique_index.dialect_options["postgresql"]["where"])

    migration_sql = AGENT_AUTOMATION_MIGRATION.read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS nexent.agent_automation_task_t" in migration_sql
    assert "CREATE TABLE IF NOT EXISTS nexent.agent_automation_run_t" in migration_sql
    assert "CREATE TABLE IF NOT EXISTS nexent.agent_automation_proposal_t" in migration_sql
    assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_automation_conversation_active" in migration_sql
    assert "WHERE delete_flag = 'N' AND status <> 'DELETED'" in migration_sql


def test_active_scheduled_occurrence_has_unique_partial_index():
    index_names = {index.name for index in AgentAutomationTask.metadata.tables[
        "nexent.agent_automation_run_t"
    ].indexes}
    assert "uq_agent_automation_active_occurrence" in index_names

    migration_sql = AGENT_AUTOMATION_MIGRATION.read_text(encoding="utf-8")
    assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_automation_active_occurrence" in migration_sql
    assert "status IN ('QUEUED', 'RUNNING')" in migration_sql


def test_proposal_source_message_has_unique_partial_index():
    index_names = {index.name for index in AgentAutomationProposal.__table__.indexes}
    assert "uq_agent_automation_proposal_source_message" in index_names

    unique_index = next(
        index for index in AgentAutomationProposal.__table__.indexes
        if index.name == "uq_agent_automation_proposal_source_message"
    )
    assert unique_index.unique is True
    assert "source_message_id IS NOT NULL" in str(
        unique_index.dialect_options["postgresql"]["where"]
    )

    migration_sql = AGENT_AUTOMATION_TOOL_MIGRATION.read_text(encoding="utf-8")
    assert "ADD COLUMN IF NOT EXISTS source_message_id BIGINT" in migration_sql
    assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_automation_proposal_source_message" in migration_sql
    assert "idempotency_key" not in AgentAutomationProposal.__table__.columns
    proposal_table_sql = migration_sql.split(
        "CREATE TABLE IF NOT EXISTS nexent.agent_automation_proposal_t",
        maxsplit=1,
    )[1].split(");", maxsplit=1)[0]
    assert "idempotency_key" not in proposal_table_sql
    assert (
        "ALTER TABLE nexent.agent_automation_proposal_t\n"
        "    ADD COLUMN IF NOT EXISTS idempotency_key"
        not in migration_sql
    )


def test_run_capability_check_column_is_removed_from_schema():
    assert "capability_check" not in AgentAutomationRun.__table__.columns

    init_sql = Path("deploy/sql/init.sql").read_text(encoding="utf-8")
    migration_sql = AGENT_AUTOMATION_MIGRATION.read_text(encoding="utf-8")

    assert "agent_automation_run_t" not in init_sql
    assert "capability_check JSONB" not in init_sql
    assert "capability_check JSONB" not in migration_sql
    assert "DROP COLUMN IF EXISTS capability_check" in migration_sql


def test_task_crud_helpers_cover_owner_scoped_success_paths(monkeypatch):
    payload = {"task_id": 1, "status": "ACTIVE"}
    result = _RecordingResult(payload=payload, rows=[payload])
    session = _install_recording_session(monkeypatch, result)

    assert automation_execution.create_task({"title": "task"}, "user") == payload
    assert automation_execution.get_task(1, "tenant", "user") == payload
    assert automation_execution.get_task_by_conversation(9, "user") == payload
    assert automation_execution.get_task_by_conversation(9, "user", include_deleted=True) == payload
    assert agent_automation_db.list_tasks("tenant", "user") == [payload]
    assert automation_execution.update_task(1, "tenant", "user", {"title": "updated"}) == payload
    assert (
        agent_automation_db.update_task_if_lock_owner(
            1,
            "tenant",
            "user",
            "scheduler-a",
            {"status": "COMPLETED"},
        )
        == payload
    )
    assert agent_automation_db.soft_delete_task(1, "tenant", "user") is True
    assert agent_automation_db.soft_delete_task_by_conversation(9, "user") == 1
    assert len(session.calls) == 9


def test_pause_tasks_by_agent_soft_pauses_active_rows_and_releases_leases(monkeypatch):
    result = _RecordingResult(rowcount=2)
    session = _install_recording_session(monkeypatch, result)

    assert agent_automation_db.pause_tasks_by_agent(7, "tenant", "user") == 2

    statement = session.calls[0][0]
    sql = str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "UPDATE nexent.agent_automation_task_t" in sql
    assert "status='PAUSED_BY_SYSTEM'" in sql
    assert "lock_owner=NULL" in sql and "lock_until=NULL" in sql
    assert "agent_id = 7" in sql and "tenant_id = 'tenant'" in sql
    assert "delete_flag = 'N'" in sql and "status = 'ACTIVE'" in sql
    # Records are kept: no delete_flag write and no DELETED status.
    assert "delete_flag='Y'" not in sql and "'DELETED'" not in sql


def test_pause_tasks_by_agent_reports_zero_when_nothing_matches(monkeypatch):
    result = _RecordingResult(rowcount=0)
    _install_recording_session(monkeypatch, result)

    assert agent_automation_db.pause_tasks_by_agent(7, "tenant", "user") == 0


def test_proposal_crud_helpers_cover_pending_and_accepted_updates(monkeypatch):
    payload = {"proposal_id": 2, "status": "PENDING"}
    result = _RecordingResult(payload=payload, rowcount=1)
    _install_recording_session(monkeypatch, result)

    assert automation_proposal_store.create_proposal({"agent_id": 1}, "user") == payload
    assert automation_proposal_store.get_proposal(2, "tenant", "user") == payload
    assert automation_proposal_store.get_proposal_by_source_message(12, "tenant", "user") == payload
    assert automation_proposal_store.update_proposal_status(2, "tenant", "user", "ACCEPTED") is True
    assert agent_automation_db.update_proposal_task(2, "tenant", "user", {"title": "task"}) is True
    assert (
        agent_automation_db.update_proposal(
            2,
            "tenant",
            "user",
            {"title": "task"},
            {"executable": True},
            "PENDING",
        )
        is True
    )


def test_confirmation_lookup_reads_only_metadata_with_a_conversation_index(monkeypatch):
    receipt = {"proposal_id": 13, "status": "ACCEPTED", "expires_at": None, "confirmed_task_id": 21}
    session = _install_recording_session(monkeypatch, _RecordingResult(rows=[receipt]))

    assert automation_proposal_store.list_confirmation_proposals(42, "tenant", "owner") == [receipt]
    query = session.calls[0][0]
    assert list(query.selected_columns.keys()) == list(receipt)
    parameters = query.compile().params
    assert parameters["conversation_id_1"] == 42
    assert parameters["tenant_id_1"] == parameters["tenant_id_2"] == "tenant"
    assert parameters["user_id_1"] == parameters["user_id_2"] == "owner"
    assert parameters["delete_flag_1"] == parameters["delete_flag_2"] == "N"

    index = next(
        index for index in AgentAutomationProposal.__table__.indexes
        if index.name == "idx_agent_automation_proposal_conversation"
    )
    index_sql = str(CreateIndex(index).compile(dialect=postgresql.dialect()))
    assert "(tenant_id, user_id, conversation_id, proposal_id DESC)" in index_sql
    assert "WHERE delete_flag = 'N'" in index_sql


def test_link_proposal_message_unit_updates_private_card_references(monkeypatch):
    proposal = SimpleNamespace(
        proposed_task={"title": "生成日报"},
        update_time=None,
        updated_by=None,
    )
    _install_recording_session(monkeypatch, _RecordingResult(payload=proposal))

    linked = agent_automation_db.link_proposal_message_unit(
        2,
        "tenant",
        "user",
        31,
        41,
    )

    assert linked is True
    assert proposal.proposed_task == {
        "title": "生成日报",
        "_conversation_message_id": 31,
        "_conversation_unit_id": 41,
    }
    assert proposal.updated_by == "user"


def test_link_proposal_message_unit_returns_false_when_proposal_is_missing(monkeypatch):
    _install_recording_session(monkeypatch, _RecordingResult(payload=None))

    assert agent_automation_db.link_proposal_message_unit(
        2,
        "tenant",
        "user",
        31,
        41,
    ) is False


def test_run_crud_helpers_cover_lifecycle_and_owner_filters(monkeypatch):
    payload = {"run_id": 3, "task_id": 1, "status": "RUNNING"}
    result = _RecordingResult(payload=payload, rows=[payload], rowcount=1)
    _install_recording_session(monkeypatch, result)

    assert agent_automation_db.create_run({"task_id": 1}, "user") == payload
    assert (
        automation_execution.update_run(
            3,
            {"status": "SUCCEEDED"},
            user_id="user",
            expected_statuses=["RUNNING"],
        )
        == payload
    )
    assert automation_execution.update_run(3, {"status": "FAILED"}) == payload
    assert automation_execution.get_run(3, "tenant", "user") == payload
    assert automation_execution.cancel_run(3, "tenant", "user", "cancel") == payload
    assert agent_automation_db.soft_delete_run(3, "tenant", "user", ["CANCELED"]) == payload
    assert agent_automation_db.cancel_runs_by_conversation(9, "user", "tenant", "deleted") == 1
    assert agent_automation_db.list_runs(1, "tenant", "user", limit=1) == [payload]
    assert agent_automation_db.has_active_run_for_conversation(9, "user", "tenant") is True


def test_list_runs_paginated_counts_and_applies_offset(monkeypatch):
    class CountResult:
        def scalar_one(self):
            return 7

    class RowsResult:
        def scalars(self):
            return self

        def all(self):
            return [{"run_id": 6}]

    class PaginatedSession(_FakeSession):
        def __init__(self):
            super().__init__()
            self.statements = []

        def execute(self, statement, params=None):
            self.statements.append(statement)
            return CountResult() if len(self.statements) == 1 else RowsResult()

    fake_session = PaginatedSession()

    @contextmanager
    def fake_get_db_session():
        yield fake_session

    monkeypatch.setattr(agent_automation_db, "get_db_session", fake_get_db_session)
    monkeypatch.setattr(agent_automation_db, "as_dict", lambda value: value)

    result = agent_automation_db.list_runs_paginated(1, "tenant", "user", page=2, page_size=5)

    assert result == {
        "items": [{"run_id": 6}],
        "total": 7,
        "page": 2,
        "page_size": 5,
    }
    assert "count" in str(fake_session.statements[0]).lower()
    assert "LIMIT" in str(fake_session.statements[1])
    assert "OFFSET" in str(fake_session.statements[1])


def test_lease_recovery_helpers_cover_empty_and_success_paths(monkeypatch):
    assert agent_automation_db.get_active_run_task_ids([], "tenant", "user") == set()

    result = _RecordingResult(payload=1, rowcount=2)
    session = _install_recording_session(monkeypatch, result)

    assert agent_automation_db.release_task_lock(1) is True
    assert agent_automation_db.release_task_lock(1, "scheduler-a") is True
    assert agent_automation_db.recover_orphaned_runs() == 2
    assert agent_automation_db.release_all_task_locks() == 2
    assert agent_automation_db.release_expired_locks() == 2
    recovery_sql = next(
        str(statement)
        for statement, _ in session.calls
        if "AUTOMATION_LEASE_EXPIRED" in str(statement)
    )
    assert "status = 'RUNNING'" in recovery_sql
    assert "QUEUED" not in recovery_sql


@pytest.mark.parametrize("method", ["recover_orphaned_runs", "release_all_task_locks"])
def test_automation_recovery_uses_existing_transaction(monkeypatch, method):
    opened_session = _install_recording_session(monkeypatch, _RecordingResult(rowcount=4))
    batch_session = _RecordingSession(_RecordingResult(rowcount=1))

    assert getattr(agent_automation_db, method)(db_session=batch_session) == 1

    assert not opened_session.calls
    assert len(batch_session.calls) == 1


def test_optional_database_rows_return_empty_values(monkeypatch):
    result = _RecordingResult(payload=None, rows=[], rowcount=0)
    _install_recording_session(monkeypatch, result)

    assert automation_execution.get_task(1, "tenant", "user") is None
    assert automation_execution.get_task_by_conversation(9, "user") is None
    assert automation_execution.update_task(1, "tenant", "user", {}) is None
    assert automation_proposal_store.get_proposal(2, "tenant", "user") is None
    assert automation_proposal_store.get_proposal_by_source_message(12, "tenant", "user") is None
    assert automation_execution.get_run(3, "tenant", "user") is None
    assert automation_execution.cancel_run(3, "tenant", "user", "cancel") is None
    assert agent_automation_db.soft_delete_run(3, "tenant", "user", ["FAILED"]) is None
    assert agent_automation_db.has_active_run_for_conversation(9, "user", "tenant") is False
    assert agent_automation_db.renew_task_lock(1, "scheduler-a", 30) is False
