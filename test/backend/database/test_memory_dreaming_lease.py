# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for Dreaming lease store DB functions (AC-028, AC-029, AC-030)."""

from contextlib import contextmanager
from datetime import datetime
from unittest.mock import MagicMock

import pytest

from management.db.memory import dreaming as memory_dreaming_db


def _mock_session(monkeypatch, module=None):
    target = module or memory_dreaming_db
    session = MagicMock()

    @contextmanager
    def _ctx():
        yield session

    monkeypatch.setattr(target, "get_db_session", _ctx)
    return session


# ---------------------------------------------------------------------------
# AC-028: claim_queued
# ---------------------------------------------------------------------------


def test_ac028_claim_queued_returns_payload(monkeypatch):
    session = _mock_session(monkeypatch)
    row = MagicMock()
    row._mapping = {
        "run_id": 42,
        "tenant_id": "t1",
        "user_id": "u1",
        "agent_id": "a1",
        "trigger_source": "manual",
    }
    session.execute.return_value.fetchone.return_value = row

    result = memory_dreaming_db.claim_queued("worker-1", 120.0)

    assert result == {
        "run_id": 42,
        "tenant_id": "t1",
        "user_id": "u1",
        "agent_id": "a1",
        "trigger_source": "manual",
    }
    sql_text = str(session.execute.call_args[0][0])
    assert "FOR UPDATE SKIP LOCKED" in sql_text
    assert "LIMIT 1" in sql_text
    assert "status = 'queued'" in sql_text
    assert "lock_owner" in sql_text
    assert "lock_until" in sql_text


def test_ac028_claim_queued_returns_none_when_empty(monkeypatch):
    session = _mock_session(monkeypatch)
    session.execute.return_value.fetchone.return_value = None

    result = memory_dreaming_db.claim_queued("worker-1", 120.0)

    assert result is None


# ---------------------------------------------------------------------------
# AC-029: renew_lease
# ---------------------------------------------------------------------------


def test_ac029_renew_lease_succeeds_when_owned(monkeypatch):
    session = _mock_session(monkeypatch)
    session.execute.return_value.scalar_one_or_none.return_value = 42

    result = memory_dreaming_db.renew_lease(42, "worker-1", 120.0)

    assert result is True
    sql_text = str(session.execute.call_args[0][0])
    assert "lock_owner = :owner_id" in sql_text
    assert "lock_until > now()" in sql_text


# ---------------------------------------------------------------------------
# AC-030: release_lease
# ---------------------------------------------------------------------------


def test_ac030_release_lease_succeeds_when_owned(monkeypatch):
    session = _mock_session(monkeypatch)
    session.execute.return_value.scalar_one_or_none.return_value = 42

    result = memory_dreaming_db.release_lease(42, "worker-1")

    assert result is True
    sql_text = str(session.execute.call_args[0][0])
    assert "lock_owner = NULL" in sql_text
    assert "lock_until = NULL" in sql_text
    assert "lock_owner = :owner_id" in sql_text


# ---------------------------------------------------------------------------
# AC-030: recover_stale
# ---------------------------------------------------------------------------


def test_startup_recovery_includes_unexpired_running_leases(monkeypatch):
    session = _mock_session(monkeypatch)
    session.execute.return_value.rowcount = 2

    result = memory_dreaming_db.recover_stale(include_unexpired=True)

    assert result == 2
    sql_text = str(session.execute.call_args[0][0])
    assert "status = 'running'" in sql_text
    assert "lock_until < now()" not in sql_text


def test_timeline_lock_respects_remaining_budget(monkeypatch):
    from types import SimpleNamespace
    from sqlalchemy.exc import OperationalError

    session = _mock_session(monkeypatch)
    monkeypatch.setattr(memory_dreaming_db, "monotonic", lambda: 1.0)
    monkeypatch.setattr(memory_dreaming_db, "lock_memory_timeline", MagicMock(
        side_effect=OperationalError("lock", {}, SimpleNamespace(pgcode="55P03")),
    ))
    with pytest.raises(memory_dreaming_db.DreamingCutoffBusy):
        memory_dreaming_db.read_evidence_cutoff("t", "u", deadline=1.0625)
    assert session.execute.call_args.args[1] == {"timeout": "62ms"}
    session.reset_mock()
    with pytest.raises(memory_dreaming_db.DreamingCutoffBusy):
        memory_dreaming_db.read_evidence_cutoff("t", "u", deadline=0.9)
    session.execute.assert_not_called()


def test_draft_queue_progress_uses_same_job(monkeypatch):
    session = _mock_session(monkeypatch)
    session.execute.return_value.scalar_one_or_none.return_value = "queued"
    assert memory_dreaming_db.requeue(8, retry_reason="timeline_busy", retries=3) == "queued"
    assert session.execute.call_args.args[1] == {"run_id": 8, "reason": "timeline_busy", "retries": 3}
    query = session.query.return_value
    query.filter_by.return_value.first.return_value = MagicMock(status="running", draft={"position": 1}, create_time=datetime(2026, 12, 18))
    assert memory_dreaming_db.read_run_state(8) == ("running", {"position": 1}, "2026-12-18T00:00:00Z")
    locked = query.filter.return_value.with_for_update.return_value
    locked.first.return_value = (8,)
    assert memory_dreaming_db.lock_running_draft(8)
    locked.first.return_value = None
    assert not memory_dreaming_db.lock_running_draft(8)
    query.filter.return_value.first.return_value = (9,)
    assert memory_dreaming_db.has_other_draft("t", "u", "a", 8)
    session.execute.return_value.mappings.return_value = [{"content": "summary", "evidence_ids": [10]}]
    assert memory_dreaming_db.read_draft_batches(8, 0, 0, 2)[0]["evidence_ids"] == [10]
    assert not memory_dreaming_db.save_draft_batch(8, 1, 0, "summary", [10])
    locked.first.return_value = (8,)
    assert memory_dreaming_db.save_draft_batch(8, 1, 0, "summary", [10])
    assert session.execute.call_args.args[1]["stage"] == 1
    session.execute.return_value.rowcount = 0
    with pytest.raises(RuntimeError, match="already exists"):
        memory_dreaming_db.save_draft_batch(8, 1, 0, "duplicate", [10])
    query.filter.return_value.update.return_value = 1
    assert memory_dreaming_db.mark_draft_promoted(8, [10]) == 1
    row = MagicMock()
    query.filter.return_value.first.return_value = row
    memory_dreaming_db.discard_draft(8, status="skipped", reason="draft_invalidated")
    assert row.status == "skipped" and row.draft is None
    assert "DELETE" in str(session.execute.call_args.args[0])
