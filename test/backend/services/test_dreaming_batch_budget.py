# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Regression coverage for Dreaming cross-batch continuation and publication."""

from contextlib import nullcontext
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from management.services.memory.dreaming import service as dreaming
from nexent.memory.dreaming import DreamingSummarizationOutput


@pytest.fixture(autouse=True)
def memory_policy(monkeypatch):
    monkeypatch.setattr(dreaming.memory_dreaming_db, "read_evidence_cutoff", lambda *_, **_options: dreaming._utcnow())
    monkeypatch.setattr(dreaming, "dreaming_allowed", lambda *_: True)
    monkeypatch.setattr(dreaming, "source_agent_allows_memory", lambda *_: True)
    monkeypatch.setattr(dreaming, "get_user_configs", lambda *_: {"MEMORY_SWITCH": "Y"})
    monkeypatch.setattr(dreaming.memory_dreaming_db, "read_evidence_checkpoint", lambda *_: (None, set()))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "try_scope_lock", lambda *_: nullcontext(True))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "update_audit", MagicMock())
    monkeypatch.setattr(dreaming.memory_dreaming_db, "finish_audit", MagicMock())
    monkeypatch.setattr(dreaming.memory_dreaming_db, "get_thresholds", lambda *_: {})
    monkeypatch.setattr(dreaming.memory_record_db, "apply_dreaming_phase", MagicMock())


@pytest.mark.parametrize("first_run_ends", ["token_budget", "timeout", "fallback", "queue_slice"])
def test_partial_publication_carries_evidence_and_reconsiders_it_without_new_hits(
    monkeypatch, first_run_ends,
):
    now = datetime(2026, 12, 17, 12)
    records = [
        {"memory_id": 7, "content": "Prefers quiet workspaces",
         "agent_id": "1", "tenant_id": "t", "user_id": "u", "create_time": now},
        {"memory_id": 8, "content": "Prefers afternoon walks",
         "agent_id": "1", "tenant_id": "t", "user_id": "u", "create_time": now},
    ]
    snapshots = iter([(None, set()), (now, {8})])
    monkeypatch.setattr(dreaming, "_utcnow", lambda: now)
    monkeypatch.setattr(dreaming, "DREAMING_BATCH_EVIDENCE_TOKENS", 34)
    monkeypatch.setattr(dreaming, "DREAMING_RUN_EVIDENCE_TOKENS", 34 if first_run_ends == "token_budget" else 90)
    monkeypatch.setattr(dreaming, "DREAMING_SUMMARIZATION_BACKOFF_BASE_SECONDS", 0)
    monkeypatch.setattr(dreaming.memory_dreaming_db, "read_evidence_checkpoint", lambda *_: next(snapshots))
    monkeypatch.setattr(dreaming.memory_record_db, "update_memory_record", MagicMock())
    active = None

    def publish(**kwargs):
        nonlocal active
        active = {"version_id": 10 if active is None else 11, **kwargs}
        return active

    monkeypatch.setattr(dreaming.memory_long_term_db, "get_active", lambda *_: active)
    monkeypatch.setattr(dreaming.memory_long_term_db, "create_and_activate", publish)
    summarize = MagicMock(side_effect=[
        DreamingSummarizationOutput(markdown="## Workspaces\n\n- Prefers quiet workspaces"),
        DreamingSummarizationOutput(markdown="## Preferences at Work\n\n- Prefers quiet workspaces and afternoon walks"),
    ])
    runner = dreaming.MemoryDreamingService(record_service=MagicMock(), summarizer=summarize)
    monkeypatch.setattr(runner, "_eligible_source_records", MagicMock(side_effect=[records, records[1:]]))
    monkeypatch.setattr(runner, "_run_light", MagicMock(return_value={}))
    if first_run_ends in {"timeout", "fallback"}:
        build = dreaming.build_user_memory_summary

        def interrupt_second_batch(**kwargs):
            if kwargs["run_id"] == 1 and "walks" in kwargs["new_units"][0].content:
                if first_run_ends == "timeout":
                    raise TimeoutError
                return SimpleNamespace(mechanical_truncation=True, omitted_evidence_ids=[])
            return build(**kwargs)

        monkeypatch.setattr(dreaming, "build_user_memory_summary", interrupt_second_batch)

    first = runner.run(tenant_id="t", user_id="u", agent_id="1", run_id=1,
                       min_score=0, min_recall_count=0, min_unique_queries=0,
                       batch_limit=1 if first_run_ends == "queue_slice" else None)
    assert dreaming.memory_dreaming_db.finish_audit.call_args.kwargs.get("enqueue_continuation", False) == (
        first_run_ends == "queue_slice"
    )
    assert first["version"]["evidence_ids"] == ["7"]
    assert first["decisions"][1]["reason"] == "processing_deferred"
    second = runner.run(tenant_id="t", user_id="u", agent_id="1", run_id=2)
    assert second["promoted_count"] == 1
    assert second["version"]["expected_active_version_id"] == 10
    assert second["version"]["evidence_ids"] == ["7", "8"]
    assert "quiet workspaces" in summarize.call_args.args[0].prior_markdown


def test_model_timeout_leaves_candidates_deferred_without_publishing(monkeypatch):
    now = datetime(2026, 12, 17, 12)
    monkeypatch.setattr(dreaming.memory_long_term_db, "get_active", lambda *_: None)
    summarize = MagicMock(side_effect=TimeoutError)
    runner = dreaming.MemoryDreamingService(record_service=MagicMock(), summarizer=summarize)
    monkeypatch.setattr(runner, "_run_light", MagicMock(return_value={}))
    monkeypatch.setattr(runner, "_eligible_source_records", lambda *_: [
        {"memory_id": 7, "content": "Prefers quiet workspaces",
         "agent_id": "1", "tenant_id": "t", "user_id": "u", "create_time": now},
    ])

    result = runner.run(tenant_id="t", user_id="u", agent_id="1", run_id=1,
                        min_score=0, min_recall_count=0, min_unique_queries=0)

    assert result["reason"] == "processing_deferred"
    assert result["decisions"][0]["reason"] == "processing_deferred"
    assert result["version"] is None
    summarize.assert_called_once()
    assert "enqueue_continuation" not in dreaming.memory_dreaming_db.finish_audit.call_args.kwargs


def test_oversized_pending_record_does_not_delay_an_ordinary_batch(monkeypatch):
    now = datetime(2026, 12, 17, 12)
    legacy = "记" * 5000
    records = [
        {"memory_id": 7, "content": legacy, "agent_id": "1", "tenant_id": "t", "user_id": "u", "create_time": now},
        {"memory_id": 8, "content": "Prefers afternoon walks", "agent_id": "1", "tenant_id": "t", "user_id": "u", "create_time": now},
    ]
    checkpoint = iter([(now, {7}), (now, {7}), (now, {7})])
    monkeypatch.setattr(dreaming.memory_dreaming_db, "read_evidence_checkpoint", lambda *_: next(checkpoint))
    monkeypatch.setattr(dreaming.memory_long_term_db, "get_active", lambda *_: None)
    publish = MagicMock(return_value={"version_id": 18})
    monkeypatch.setattr(dreaming.memory_long_term_db, "create_and_activate", publish)
    summarize = MagicMock(side_effect=[
        TimeoutError,
        DreamingSummarizationOutput(markdown="## Exercise\n\n- Prefers afternoon walks"),
    ])
    runner = dreaming.MemoryDreamingService(record_service=MagicMock(), summarizer=summarize)
    monkeypatch.setattr(runner, "_eligible_source_records", MagicMock(side_effect=[records[:1], records]))
    monkeypatch.setattr(runner, "_run_light", MagicMock(return_value={}))
    monkeypatch.setattr(dreaming.memory_record_db, "update_memory_record", MagicMock())

    def run(run_id):
        return runner.run(tenant_id="t", user_id="u", agent_id="1", run_id=run_id, batch_limit=1,
                          min_score=0, min_recall_count=0, min_unique_queries=0)

    assert run(1)["reason"] == "processing_deferred"
    assert run(2)["promoted_count"] == 1
    assert publish.call_args.kwargs["evidence_ids"] == ["8"]
    assert summarize.call_args_list[0].args[0].units[0].content == legacy
    assert dreaming.memory_dreaming_db.finish_audit.call_args.kwargs["enqueue_continuation"]


def test_scheduled_run_persists_plan_and_resumes_it(monkeypatch):
    now = datetime(2026, 12, 21, 12)
    runner = dreaming.MemoryDreamingService(record_service=MagicMock())
    monkeypatch.setattr(dreaming, "get_db_session", lambda: nullcontext(object()))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "get_draft", lambda _: None)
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
        return runner.run(tenant_id="t", user_id="u", agent_id="1", run_id=9, scheduled=True,
                          min_score=0, min_recall_count=0, min_unique_queries=0)

    assert step()["status"] == "queued"
    state = dreaming.memory_dreaming_db.update_audit.call_args.args[1]["draft"]
    assert state["batches"][0][0][0] == 7
    dreaming.memory_dreaming_db.finish_audit.assert_not_called()
    monkeypatch.setattr(dreaming.memory_dreaming_db, "get_draft", lambda _: state)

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
    runner = dreaming.MemoryDreamingService(record_service=MagicMock())
    monkeypatch.setattr(dreaming, "get_db_session", lambda: nullcontext(object()))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "try_scope_lock",
                        lambda *_: nullcontext(failure != "scope_lock"))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "has_other_draft", lambda *_: failure == "other_draft")
    monkeypatch.setattr(dreaming.memory_dreaming_db, "get_draft",
                        lambda _: {"stage": 1} if failure in {"reduce_timeout", "changed_source", "source_disabled"} else None)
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
    result = runner.run(tenant_id="t", user_id="u", agent_id="1", run_id=9, scheduled=True)
    assert result == {"run_id": 9, "status": status, "reason": reason}
    dreaming.memory_dreaming_db.finish_audit.assert_not_called()
    if status == "queued":
        discard.assert_not_called()
    else:
        discard.assert_called_once_with(9, status=status, reason=reason)
