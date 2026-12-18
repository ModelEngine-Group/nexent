# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify the database boundary for Dreaming eligibility and checkpoints."""

from contextlib import nullcontext
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Query, Session

from management.db.memory import dreaming, record
from management.db.memory.models import MemoryDreamingAudit, MemoryDreamingDecision


@pytest.mark.parametrize("agent_id", [None, "7"])
def test_evidence_query_filters_by_creation_recall_and_pending_ids(monkeypatch, agent_id):
    since, through = datetime(2026, 1, 1), datetime(2026, 1, 8)
    statements = []

    def capture(query):
        statements.append(query.statement.compile(dialect=postgresql.dialect()))
        return []

    with Session() as session:
        monkeypatch.setattr(record, "get_db_session", lambda: nullcontext(session))
        monkeypatch.setattr(Query, "all", capture)
        assert record.list_memory_records(
            "tenant", user_id="user", agent_id=agent_id, layer="agent", status="active",
            evidence_window=(since, through), pending_memory_ids={19}, limit=None,
        ) == []

    statement, = statements
    sql = str(statement)
    assert "memory_records_t.create_time >=" in sql
    assert "memory_records_t.create_time <" in sql
    assert "coalesce(nexent.memory_retrieval_hits_t.create_time, nexent.memory_retrieval_hits_t.occurred_at) >=" in sql
    assert "coalesce(nexent.memory_retrieval_hits_t.create_time, nexent.memory_retrieval_hits_t.occurred_at) <" in sql
    assert "memory_retrieval_hits_t.memory_id = nexent.memory_records_t.memory_id" in sql
    assert "memory_retrieval_hits_t.user_id = nexent.memory_records_t.user_id" in sql
    assert "memory_retrieval_hits_t.tenant_id =" in sql
    assert ("memory_retrieval_hits_t.agent_id =" in sql) is (agent_id is not None)
    assert "memory_records_t.memory_id IN" in sql
    assert list(statement.params.values()).count(since) == 2
    assert list(statement.params.values()).count(through) == 2
    assert [19] in statement.params.values()
    assert statement.statement._limit_clause is None


@pytest.mark.parametrize("checkpoint_exists", [False, True])
def test_checkpoint_reads_only_successful_runs_and_live_deferred_ids(monkeypatch, checkpoint_exists):
    boundary = datetime(2026, 1, 8)
    audit = SimpleNamespace(run_id=12, evidence_through=boundary) if checkpoint_exists else None
    session = MagicMock()
    monkeypatch.setattr(dreaming, "get_db_session", lambda: nullcontext(session))
    first, pending = MagicMock(), MagicMock()
    session.query.side_effect = [first, pending]
    first.filter.return_value.order_by.return_value.first.return_value = audit
    pending.filter.return_value.all.return_value = [(7,), (9,)]

    result = dreaming.read_evidence_checkpoint("tenant", "user", "7")

    assert result == ((boundary, {7, 9}) if checkpoint_exists else (None, set()))
    assert session.query.call_args_list[0].args == (MemoryDreamingAudit,)
    audit_filters = first.filter.call_args.args
    assert all(any(actual.compare(expected) for actual in audit_filters) for expected in [
        MemoryDreamingAudit.tenant_id == "tenant",
        MemoryDreamingAudit.user_id == "user",
        MemoryDreamingAudit.agent_id == "7",
        MemoryDreamingAudit.status == "completed",
        MemoryDreamingAudit.evidence_through.isnot(None),
        MemoryDreamingAudit.delete_flag == "N",
    ])
    order = first.filter.return_value.order_by.call_args.args
    assert order[0].compare(MemoryDreamingAudit.evidence_through.desc())
    assert order[1].compare(MemoryDreamingAudit.run_id.desc())
    if checkpoint_exists:
        pending_filters = pending.filter.call_args.args
        assert all(any(actual.compare(expected) for actual in pending_filters) for expected in [
            MemoryDreamingDecision.run_id == 12,
            MemoryDreamingDecision.reason == "processing_deferred",
            MemoryDreamingDecision.delete_flag == "N",
        ])
    else:
        session.query.assert_called_once()
        pending.filter.assert_not_called()


def test_cutoff_samples_database_clock_under_exclusive_lock(monkeypatch):
    session = MagicMock()
    time = datetime(2026, 1, 8)
    monkeypatch.setattr(dreaming, "get_db_session", lambda: nullcontext(session))
    lock = MagicMock()
    monkeypatch.setattr(dreaming, "lock_memory_timeline", lock)

    def read(statement):
        lock.assert_called_once_with(session, "tenant", "user")
        assert "clock_timestamp()" in str(statement)
        return time

    session.scalar.side_effect = read
    assert dreaming.read_evidence_cutoff("tenant", "user") == time
