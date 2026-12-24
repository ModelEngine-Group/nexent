# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Regression coverage for Dreaming cross-batch continuation and publication."""

from contextlib import nullcontext
from datetime import datetime
from unittest.mock import MagicMock

import pytest

from management.services.memory.dreaming import service as dreaming


@pytest.fixture(autouse=True)
def memory_policy(monkeypatch):
    monkeypatch.setattr(dreaming.memory_dreaming_db, "read_evidence_cutoff", lambda *_, **_options: dreaming._utcnow())
    monkeypatch.setattr(dreaming, "dreaming_allowed", lambda *_: True)
    monkeypatch.setattr(dreaming, "source_agent_allows_memory", lambda *_: True)
    monkeypatch.setattr(dreaming, "get_user_configs", lambda *_: {"MEMORY_SWITCH": "Y"})
    monkeypatch.setattr(
        dreaming,
        "get_config_snapshot",
        lambda: {
            "RECENCY_HALF_LIFE_DAYS": 14,
            "DREAMING_SCHEDULER_LEASE_SECONDS": 120.0,
        },
    )
    monkeypatch.setattr(dreaming.memory_dreaming_db, "read_evidence_checkpoint", lambda *_: (None, set()))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "try_scope_lock", lambda *_: nullcontext(True))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "update_audit", MagicMock())
    monkeypatch.setattr(dreaming.memory_dreaming_db, "finish_audit", MagicMock())
    monkeypatch.setattr(dreaming.memory_dreaming_db, "get_thresholds", lambda *_: {})
    monkeypatch.setattr(dreaming.memory_record_db, "apply_dreaming_phase", MagicMock())


def test_scheduled_run_persists_plan_and_resumes_it(monkeypatch):
    now = datetime(2026, 12, 21, 12)
    runner = dreaming.MemoryDreamingService()
    monkeypatch.setattr(dreaming, "get_db_session", lambda: nullcontext(object()))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "read_run_state", lambda _: ("running", None, "2026-12-18T00:15:00Z"))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "has_other_draft", lambda *_: False)
    monkeypatch.setattr(dreaming.memory_dreaming_db, "requeue", lambda _, **kw: "queued")
    monkeypatch.setattr(dreaming.memory_long_term_db, "get_active", lambda *_: None)
    monkeypatch.setattr(dreaming.memory_record_db, "update_memory_record", MagicMock())
    monkeypatch.setattr(runner, "_run_light", MagicMock(return_value={}))
    monkeypatch.setattr(runner, "_eligible_source_records", lambda *_: [
        {"memory_id": 7, "content": "Prefers quiet workspaces", "agent_id": "1",
         "tenant_id": "t", "user_id": "u", "create_time": now},
    ])

    def step():
        return runner.run(tenant_id="t", user_id="u", agent_id="1", run_id=9,
                          min_score=0, min_recall_count=0, min_unique_queries=0)

    assert step()["status"] == "queued"
    state = dreaming.memory_dreaming_db.update_audit.call_args.args[1]["draft"]
    assert state["batches"][0][0][0] == 7
    dreaming.memory_dreaming_db.finish_audit.assert_not_called()
    monkeypatch.setattr(dreaming.memory_dreaming_db, "read_run_state", lambda _: ("running", state, "2026-12-18T00:15:00Z"))

    def continue_draft(**kwargs):
        kwargs["authorize"]({"1"})
        assert kwargs["state"] is state
        raise TimeoutError

    monkeypatch.setattr(dreaming.drafts, "advance", continue_draft)
    assert step()["reason"] == "batch_timeout"
    monkeypatch.setattr(dreaming.memory_dreaming_db, "requeue", lambda _, **kw: "failed")
    defer = MagicMock(return_value={"status": "queued"})
    monkeypatch.setattr(dreaming.drafts, "defer_map_batch", defer)
    assert step()["status"] == "queued"
    defer.assert_called_once_with(9, state)


@pytest.mark.parametrize("failure, status, reason", [
    ("scope_lock", "queued", "lock_busy"),
    ("other_draft", "queued", "scope_has_draft"),
    ("timeline", "failed", "timeline_busy"),
    ("reduce_timeout", "failed", "batch_timeout"),
    ("changed_source", "skipped", "draft_invalidated"),
    ("source_disabled", "skipped", "memory_disabled"),
])
def test_scheduled_run_keeps_checkpoint_on_incomplete_work(monkeypatch, failure, status, reason):
    runner = dreaming.MemoryDreamingService()
    monkeypatch.setattr(dreaming, "get_db_session", lambda: nullcontext(object()))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "try_scope_lock",
                        lambda *_: nullcontext(failure != "scope_lock"))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "has_other_draft", lambda *_: failure == "other_draft")
    state = {"stage": 1} if failure in {"reduce_timeout", "changed_source", "source_disabled"} else None
    monkeypatch.setattr(dreaming.memory_dreaming_db, "read_run_state",
                        lambda _: ("running", state, "2026-12-18T00:15:00Z"))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "requeue", lambda _, **kw: status)
    discard = MagicMock()
    monkeypatch.setattr(dreaming.memory_dreaming_db, "discard_draft", discard)
    monkeypatch.setattr(dreaming.memory_dreaming_db, "read_evidence_cutoff",
                        MagicMock(side_effect=dreaming.memory_dreaming_db.DreamingCutoffBusy))

    def continue_draft(**kwargs):
        if failure == "reduce_timeout":
            raise TimeoutError
        if failure == "changed_source":
            raise dreaming.drafts.DraftInvalidated
        kwargs["authorize"]({"blocked"})

    monkeypatch.setattr(dreaming.drafts, "advance", continue_draft)
    monkeypatch.setattr(dreaming, "source_agent_allows_memory", lambda *_: False)
    result = runner.run(tenant_id="t", user_id="u", agent_id="1", run_id=9)
    assert result == {"run_id": 9, "status": status, "reason": reason}
    dreaming.memory_dreaming_db.finish_audit.assert_not_called()
    if status == "queued":
        discard.assert_not_called()
    else:
        discard.assert_called_once_with(9, status=status, reason=reason)


@pytest.mark.parametrize("run_state", [None, ("completed", None)])
def test_delayed_worker_cannot_replan_retired_run(monkeypatch, run_state):
    monkeypatch.setattr(dreaming.memory_dreaming_db, "read_run_state", lambda _: run_state)
    runner = dreaming.MemoryDreamingService()
    select = MagicMock()
    monkeypatch.setattr(runner, "_eligible_source_records", select)
    result = runner.run(tenant_id="t", user_id="u", agent_id="a", run_id=9)
    assert result["reason"] == "run_not_running"
    select.assert_not_called()
    dreaming.memory_dreaming_db.update_audit.assert_not_called()
    dreaming.memory_dreaming_db.finish_audit.assert_not_called()
