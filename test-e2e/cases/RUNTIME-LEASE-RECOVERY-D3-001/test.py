# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise fixed-replica reconciliation against an isolated PostgreSQL ledger."""

import os
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from contracts.errors.exceptions import AgentRunConcurrencyExceededError
from infrastructure.rdb.account_record import UserAccount, UserTenant
from infrastructure.rdb.agent_execution import (
    LEASE_SECONDS, RUNTIME_CREATOR_RESOURCES, AgentExecution, RunIdentity, active_execution_leases, begin_execution,
    read_execution,
)
from infrastructure.rdb.client import db_client
from infrastructure.rdb.conversation_record import ConversationRecord
from runtime.execution import recovery
from shared.postgres import postgres_url

pytestmark = [pytest.mark.case_id("RUNTIME-LEASE-RECOVERY-D3-001"), pytest.mark.stage("D3")]


@pytest.fixture
def ledger(monkeypatch):
    url = os.environ.get("NEXENT_TEST_RECOVERY_POSTGRES_URL") or postgres_url()
    engine = create_engine(url, hide_parameters=True, connect_args={"options": "-c lock_timeout=2s"})
    schema = "recovery_" + uuid4().hex
    isolated = engine.execution_options(schema_translate_map={"nexent": schema})
    try:
        with isolated.begin() as conn:
            conn.execute(CreateSchema(schema))
            for model in (UserAccount, UserTenant, ConversationRecord, AgentExecution):
                model.__table__.create(conn)
        factory = sessionmaker(bind=isolated)
        monkeypatch.setattr(db_client, "session_maker", factory)
        yield factory
    finally:
        try:
            with engine.begin() as conn:
                conn.execute(DropSchema(schema, cascade=True, if_exists=True))
                assert not inspect(conn).has_schema(schema)
        finally:
            engine.dispose()


def test_reclaim_deleted_runs(ledger, monkeypatch):
    repairs = []

    def journal(tenant, user, conversation, run):
        return SimpleNamespace(repair_terminal=lambda status: repairs.append((tenant, user, conversation, run, status)))

    monkeypatch.setattr(recovery, "NEXENT_RECOVERY_MODE", "fixed_replicas")
    monkeypatch.setattr(recovery, "runtime_state_service", SimpleNamespace(enabled=True))
    monkeypatch.setattr(recovery, "RunJournal", journal)
    ids = {i: uuid4().hex for i in range(1, 11)}
    with ledger.begin() as db:
        now = db.scalar(text("SELECT clock_timestamp()"))
        expired, valid = now - timedelta(minutes=5), now + timedelta(minutes=5)
        db.add(UserTenant(user_id="owner", tenant_id="tenant", delete_flag="N"))
        for i in ids:
            if i != 7:
                db.add(ConversationRecord(conversation_id=i, created_by="other" if i == 6 else "owner",
                                          delete_flag="N" if i in (3, 5, 10) else "Y"))
            if i == 10:
                continue
            scope = {2: "workbench_main", 3: "nl2agent_main", 8: "nl2skill_main"}.get(i, f"agent:{i}")
            db.add(AgentExecution(
                run_id=ids[i], conversation_id=i, tenant_id="tenant", created_by="owner", owner_id="peer",
                agent_scope=scope, delete_flag="N", status="starting" if i == 2 else "running",
                lease_until=valid if i == 4 else None if i == 9 else expired, cancellation_requested=i == 2,
                resource_versions=RUNTIME_CREATOR_RESOURCES if i == 3 else {},
            ))

    fresh = RunIdentity("tenant", "owner", 10, ids[10])
    with pytest.raises(AgentRunConcurrencyExceededError):
        begin_execution(fresh, agent_scope="agent:1", agent_limit=1)
    with ledger.begin() as peer:
        peer.scalar(select(AgentExecution).where(AgentExecution.run_id == ids[1]).with_for_update())
        recovery.reconcile_executions()
        assert peer.get(AgentExecution, ids[1], populate_existing=True).status == "running"
        assert peer.get(AgentExecution, ids[2]).status == "stopped"
        assert peer.get(AgentExecution, ids[3]).status == "failed"

    recovery.reconcile_executions()
    recovery.reconcile_executions()
    with ledger() as db:
        for i in (1, 2, 3):
            row = db.get(AgentExecution, ids[i])
            assert row.status == ("stopped" if i == 2 else "failed")
            assert row.lease_until is None and not row.journal_repair_pending
        for i in (4, 5, 6, 7, 8, 9):
            row = db.get(AgentExecution, ids[i])
            assert row.status == "running" and row.owner_id == "peer"
            assert row.lease_until == (valid if i == 4 else None if i == 9 else expired)
            assert not row.journal_repair_pending
        assert db.get(AgentExecution, ids[10]) is None
    # Creator streams use their own protocol and do not publish to the AgentOS journal.
    assert sorted(repairs) == [
        ("tenant", "owner", 1, ids[1], "failed"),
        ("tenant", "owner", 2, ids[2], "stopped"),
    ]
    begin_execution(fresh, agent_scope="agent:1", agent_limit=1)
    with ledger() as db:
        assert db.get(AgentExecution, ids[10]).status == "starting"
    recovered = RunIdentity("tenant", "owner", 1, ids[1])
    leases = active_execution_leases((recovered, fresh))
    assert set(leases) == {fresh} and 0 < leases[fresh] <= LEASE_SECONDS
    read_execution(fresh.run_id, fresh.user_id, fresh.tenant_id, fresh.conversation_id, request_stop=True)
    assert not active_execution_leases((recovered, fresh))


def test_reclaim_backlog_in_bounded_batches(ledger, monkeypatch):
    monkeypatch.setattr(recovery, "NEXENT_RECOVERY_MODE", "fixed_replicas")
    monkeypatch.setattr(recovery, "runtime_state_service", SimpleNamespace(enabled=True))
    journal = Mock()
    monkeypatch.setattr(recovery, "RunJournal", journal)
    with ledger.begin() as db:
        expired = db.scalar(text("SELECT clock_timestamp()")) - timedelta(minutes=5)
        for i in range(1, 545):
            db.add(ConversationRecord(conversation_id=i, created_by="owner", delete_flag="Y"))
            db.add(AgentExecution(
                run_id=uuid4().hex, conversation_id=i, tenant_id="tenant", created_by="owner",
                agent_scope=f"agent:{1 + i % 12}", delete_flag="N", status="running", lease_until=expired,
            ))
    for expected in (100, 200, 300, 400, 500, 544, 544):
        recovery.reconcile_executions()
        with ledger() as db:
            assert db.scalar(select(func.count()).select_from(AgentExecution).where(
                AgentExecution.status == "failed", AgentExecution.lease_until.is_(None),
                AgentExecution.journal_repair_pending.is_(False),
            )) == expected
        assert journal.return_value.repair_terminal.call_count == expected
