# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from contextlib import nullcontext
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from management.services.memory.dreaming.service import (
    DreamingRunError,
    MemoryDreamingService,
)
from test.common.memory_trace import memory_trace


@pytest.fixture(autouse=True)
def mock_automatic_memory_policy(monkeypatch):
    package = "management.services.memory.dreaming.service"
    from management.services.memory.dreaming import service as dreaming
    monkeypatch.setattr(dreaming.memory_dreaming_db, "read_evidence_cutoff", lambda *_, **__: dreaming._utcnow())
    monkeypatch.setattr(dreaming.memory_dreaming_db, "read_run_state", lambda *_: ("running", None, "2026-12-18T00:15:00Z"))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "has_other_draft", lambda *_: False)
    monkeypatch.setattr(dreaming, "get_db_session", lambda: nullcontext(object()))
    monkeypatch.setattr(f"{package}.dreaming_allowed", lambda *_: True)
    monkeypatch.setattr(f"{package}.source_agent_allows_memory", lambda *_: True)
    monkeypatch.setattr(f"{package}.get_user_configs", lambda *_: {"MEMORY_SWITCH": "Y"})
    monkeypatch.setattr(
        f"{package}.get_config_snapshot",
        lambda: {
            "RECENCY_HALF_LIFE_DAYS": 14,
            "DREAMING_SCHEDULER_LEASE_SECONDS": 120.0,
        },
    )
    monkeypatch.setattr(f"{package}.memory_dreaming_db.read_evidence_checkpoint", lambda *_: (None, set()))


def test_dreaming_plans_evidence_from_light_rem_and_deep(monkeypatch, memory_trace):
    from management.services.memory.dreaming import service as dreaming

    now = datetime.utcnow()
    record = {
        "memory_id": 7,
        "tenant_id": "t",
        "user_id": "u",
        "agent_id": "a",
        "conversation_id": "conversation-7",
        "content": "Always prefer stable transaction rollback behavior",
        "create_time": (now - timedelta(days=1)).isoformat(),
        "update_time": now.isoformat(),

        "recall_count": 3,
        "daily_count": 2,
        "grounded_count": 1,
        "last_recalled_at": now.isoformat(),
        "query_hashes": ["q1", "q2"],
        "recall_days": ["2026-07-22", "2026-07-23"],
        "light_hits": 2,
        "rem_hits": 2,
        "last_light_at": now.isoformat(),
        "last_rem_at": now.isoformat(),
        "concept_tags": [],
    }
    monkeypatch.setattr(
        "management.services.memory.dreaming.service.memory_dreaming_db.try_scope_lock",
        lambda *_: nullcontext(True),
    )
    update_audit = MagicMock()
    monkeypatch.setattr(dreaming.memory_dreaming_db, "update_audit", update_audit)
    monkeypatch.setattr(dreaming.memory_dreaming_db, "requeue", MagicMock())
    finish = MagicMock(return_value=True)
    monkeypatch.setattr(
        "management.services.memory.dreaming.service.memory_dreaming_db.finish_audit",
        finish,
    )
    monkeypatch.setattr(
        "management.services.memory.dreaming.service.memory_dreaming_db.get_thresholds",
        lambda *_args: {"long_term_max_chars": 100},
    )
    monkeypatch.setattr(
        "management.services.memory.dreaming.service.memory_retrieval_hit_db.aggregate_dreaming_stats",
        lambda *_args, **_kwargs: [
            {
                "memory_id": 7,
                "hit_count": 4,
                "grounded_count": 1,
                "days": {"2026-07-22", "2026-07-23"},
                "query_hashes": {"q1", "q2"},
                "total_retrieval_score": 3.8,
                "last_recalled_at": datetime.utcnow(),
            }
        ],
    )
    monkeypatch.setattr(
        "management.services.memory.dreaming.service.memory_record_db.list_memory_records",
        lambda *_args, **_kwargs: [record],
    )
    update_record = MagicMock(return_value=True)
    monkeypatch.setattr(
        "management.services.memory.dreaming.service.memory_record_db.update_memory_record",
        update_record,
    )
    monkeypatch.setattr(
        "management.services.memory.dreaming.service.memory_record_db.apply_dreaming_phase",
        lambda *_args, **_kwargs: True,
    )
    monkeypatch.setattr(dreaming.memory_long_term_db, "get_active", lambda *_: None)
    result = MemoryDreamingService().run(
        tenant_id="t", user_id="u", agent_id="a", run_id=42,
        min_score=0, min_recall_count=0, min_unique_queries=0,
    )
    assert result["status"] == "queued"
    saved = update_audit.call_args.args[1]
    assert saved["draft"]["config"]["long_term_max_chars"] == 100
    assert saved["decisions"][0]["reason"] == "processing_deferred"
    finish.assert_not_called()
    light_payload = update_record.call_args_list[0].args[2]
    assert light_payload["recall_count"] == 4
    assert light_payload["daily_count"] == 2
    assert light_payload["grounded_count"] == 1
    assert light_payload["query_hashes"] == ["q1", "q2"]
    spans = memory_trace()
    evidence = json.loads(spans["memory.dreaming.evidence_window"].attributes["output.value"])
    assert evidence["candidates"]["sample"] == [{"id": 7, "content": record["content"]}]
    light = spans["memory.dreaming.light"]
    assert json.loads(light.attributes["output.value"])["sample"][0]["hits"] == 4
    assert light.events[0].attributes["memory.record_id"] == 7
    rem = spans["memory.dreaming.rem"]
    assert json.loads(rem.attributes["output.value"])["classified"]["sample"][0]["id"] == 7
    assert rem.events[0].name == "memory.candidate"
    deep = spans["memory.dreaming.deep"]
    assert json.loads(deep.attributes["output.value"])["eligible"]["sample"][0]["id"] == 7
    assert deep.events[0].name == "memory.decision"
    run = spans["memory.dreaming"]
    assert json.loads(run.attributes["output.value"])["decisions"]["sample"][0]["event"] == "DEFER"
    assert run.events[0].attributes["memory.record_id"] == 7


@pytest.mark.parametrize("failing_read", ["list_memory_records", "aggregate_dreaming_stats"])
def test_ac008_failure_is_audited(monkeypatch, failing_read):
    monkeypatch.setattr(
        "management.services.memory.dreaming.service.memory_dreaming_db.try_scope_lock",
        lambda *_: nullcontext(True),
    )
    storage_error = RuntimeError("database unavailable")
    monkeypatch.setattr(
        "management.services.memory.dreaming.service.memory_record_db.list_memory_records",
        MagicMock(return_value=[], side_effect=storage_error if failing_read == "list_memory_records" else None),
    )
    monkeypatch.setattr(
        "management.services.memory.dreaming.service.memory_retrieval_hit_db.aggregate_dreaming_stats",
        MagicMock(return_value=[], side_effect=storage_error if failing_read == "aggregate_dreaming_stats" else None),
    )
    finish = MagicMock()
    monkeypatch.setattr(
        "management.services.memory.dreaming.service.memory_dreaming_db.discard_draft", finish
    )
    service = MemoryDreamingService()
    publish = MagicMock()
    monkeypatch.setattr("management.services.memory.dreaming.service.drafts.advance", publish)
    with pytest.raises(DreamingRunError) as exc_info:
        service.run(tenant_id="t", user_id="u", agent_id="a", run_id=43)
    assert exc_info.value.__cause__ is storage_error
    assert finish.call_args.kwargs["status"] == "failed"
    assert "RuntimeError" in finish.call_args.kwargs["error"]
    publish.assert_not_called()



def test_run_rejects_empty_ids():
    service = MemoryDreamingService()
    with pytest.raises(DreamingRunError, match="required"):
        service.run(tenant_id="", user_id="u", agent_id="a", run_id=42)
    with pytest.raises(DreamingRunError, match="required"):
        service.run(tenant_id="t", user_id="", agent_id="a", run_id=42)
    with pytest.raises(DreamingRunError, match="required"):
        service.run(tenant_id="t", user_id="u", agent_id="", run_id=42)


def test_list_audits_delegates(monkeypatch):
    mock_list = MagicMock(return_value=[{"run_id": 1}])
    monkeypatch.setattr(
        "management.services.memory.dreaming.service.memory_dreaming_db.list_audits", mock_list
    )

    service = MemoryDreamingService()
    result = service.list_audits("t", "u", agent_id="a", run_id=1, limit=50)

    assert result == [{"run_id": 1}]
    mock_list.assert_called_once_with("t", "u", agent_id="a", run_id=1, limit=50)





def test_get_memory_dreaming_service_singleton(monkeypatch):
    from management.services.memory.dreaming import service as mod
    monkeypatch.setattr(mod, "_service", None)

    svc1 = mod.get_memory_dreaming_service()
    svc2 = mod.get_memory_dreaming_service()

    assert svc1 is svc2
    assert isinstance(svc1, MemoryDreamingService)

    monkeypatch.setattr(mod, "_service", None)


def test_expired_window_evidence_does_not_count_toward_promotion(monkeypatch):
    from management.services.memory.dreaming import service as dreaming

    monkeypatch.setattr(dreaming.memory_record_db, "update_memory_record", MagicMock())
    monkeypatch.setattr(dreaming.memory_record_db, "apply_dreaming_phase", MagicMock())
    record = {
        "memory_id": 1, "tenant_id": "t", "user_id": "u", "agent_id": "1",
        "content": "Use this durable release policy",
        "recall_count": 30, "daily_count": 3, "grounded_count": 3,
        "query_hashes": ["old1", "old2", "old3"], "recall_days": ["2026-08-01"],
    }
    candidate, = MemoryDreamingService()._run_rem("t", [record], {})
    assert candidate.recall_count == 0
    assert candidate.daily_count == 0
    assert candidate.query_hashes == []
    assert candidate.last_recalled_at is None


def test_queued_dreaming_checks_current_policy(monkeypatch):
    from management.services.memory.dreaming import service as dreaming

    monkeypatch.setattr(dreaming, "dreaming_allowed", lambda *_: False)
    monkeypatch.setattr(dreaming.memory_dreaming_db, "update_audit", MagicMock())
    monkeypatch.setattr(dreaming.memory_dreaming_db, "try_scope_lock", lambda *_: nullcontext(True))
    finish = MagicMock()
    monkeypatch.setattr(dreaming.memory_dreaming_db, "discard_draft", finish)
    service = MemoryDreamingService()
    read_sources = MagicMock()
    monkeypatch.setattr(service, "_eligible_source_records", read_sources)

    assert service.run(tenant_id="t", user_id="u", agent_id="__user__", run_id=9) == {
        "run_id": 9, "status": "skipped", "reason": "memory_disabled",
    }
    read_sources.assert_not_called()
    finish.assert_called_once_with(9, status="skipped", reason="memory_disabled")


def test_run_reads_recency_half_life_from_changed_snapshot(monkeypatch):
    from management.services.memory.dreaming import service as dreaming

    values = {
        "RECENCY_HALF_LIFE_DAYS": 14,
        "DREAMING_SCHEDULER_LEASE_SECONDS": 120.0,
    }
    snapshot = MagicMock()
    snapshot.get.side_effect = lambda key: values[key]
    monkeypatch.setattr(dreaming, "get_config_snapshot", lambda: snapshot)
    monkeypatch.setattr(dreaming.memory_dreaming_db, "try_scope_lock", lambda *_: nullcontext(True))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "update_audit", MagicMock())
    monkeypatch.setattr(dreaming.memory_dreaming_db, "get_thresholds", lambda *_: {})
    monkeypatch.setattr(dreaming.memory_dreaming_db, "finish_audit", MagicMock())
    service = MemoryDreamingService()
    candidate = SimpleNamespace(memory_id=1, noise=0)
    decision = SimpleNamespace(
        candidate=candidate, promote=False, score=0.0, reason="test",
        metrics=SimpleNamespace(signal_count=1, context_diversity=1), archive_suggested=False,
    )
    monkeypatch.setattr(service, "_eligible_source_records", lambda *_: [])
    monkeypatch.setattr(service, "_run_light", lambda *_: {})
    monkeypatch.setattr(service, "_run_rem", lambda *_: [candidate])
    monkeypatch.setattr(dreaming.memory_long_term_db, "get_active", lambda *_: {"evidence_ids": ["1"]})
    select = MagicMock(return_value=[decision])
    monkeypatch.setattr(dreaming, "select_candidates", select)

    service.run(tenant_id="t", user_id="u", agent_id="__user__", run_id=5)
    values["RECENCY_HALF_LIFE_DAYS"] = 21
    service.run(tenant_id="t", user_id="u", agent_id="__user__", run_id=5)

    assert [
        call.kwargs["recency_half_life_days"] for call in select.call_args_list
    ] == [14, 21]


def test_run_reads_lease_deadline_from_changed_snapshot(monkeypatch):
    from management.services.memory.dreaming import service as dreaming

    values = {
        "RECENCY_HALF_LIFE_DAYS": 14,
        "DREAMING_SCHEDULER_LEASE_SECONDS": 120.0,
    }
    snapshot = MagicMock()
    snapshot.get.side_effect = lambda key: values[key]
    monkeypatch.setattr(dreaming, "get_config_snapshot", lambda: snapshot)
    monkeypatch.setattr(dreaming, "monotonic", lambda: 1000.0)
    monkeypatch.setattr(dreaming.memory_dreaming_db, "try_scope_lock", lambda *_: nullcontext(True))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "update_audit", MagicMock())
    monkeypatch.setattr(dreaming.memory_dreaming_db, "get_thresholds", lambda *_: {})
    monkeypatch.setattr(dreaming.memory_dreaming_db, "finish_audit", MagicMock())
    deadlines = []

    def read_cutoff(tenant_id, user_id, deadline=None):
        deadlines.append(deadline)
        return dreaming._utcnow()

    monkeypatch.setattr(dreaming.memory_dreaming_db, "read_evidence_cutoff", read_cutoff)
    service = MemoryDreamingService()
    monkeypatch.setattr(service, "_eligible_source_records", lambda *_: [])
    monkeypatch.setattr(service, "_run_light", lambda *_: {})
    monkeypatch.setattr(service, "_run_rem", lambda *_: [])
    monkeypatch.setattr(dreaming, "select_candidates", lambda *_args, **_kwargs: [])

    service.run(tenant_id="t", user_id="u", agent_id="a", run_id=5)
    values["DREAMING_SCHEDULER_LEASE_SECONDS"] = 30.0
    service.run(tenant_id="t", user_id="u", agent_id="a", run_id=5)

    assert deadlines == [1120.0, 1030.0]


def test_dreaming_source_queries_only_eligible_agent_memories(monkeypatch):
    from management.services.memory.dreaming import service as dreaming

    active = [
        {"agent_id": "1", "memory_id": 1},
        {"agent_id": "2", "memory_id": 2},
        {"agent_id": "1", "memory_id": 3},
        {"agent_id": "3", "memory_id": 4},
    ]
    read = MagicMock(return_value=active)
    source_allowed = MagicMock(side_effect=lambda _tenant, agent_id: agent_id == "1")
    monkeypatch.setattr(dreaming.memory_record_db, "list_memory_records", read)
    monkeypatch.setattr(dreaming, "source_agent_allows_memory", source_allowed)
    monkeypatch.setattr(dreaming, "get_user_configs", lambda *_: {"MEMORY_SWITCH": "Y", "DISABLE_AGENT_ID": ["3"]})

    assert MemoryDreamingService._eligible_source_records("t", "u", "__user__") == [active[0], active[2]]
    assert source_allowed.call_count == 2
    read.assert_called_once_with(
        "t", user_id="u", agent_id=None, layer="agent", memory_type="short_term",
        status="active", limit=None,
    )


@pytest.mark.parametrize(
    ("decision_kind", "reason"),
    [(None, "no_candidates"), (False, "no_eligible_candidates"), (True, "no_new_evidence")],
)
def test_dreaming_no_publication_reports_specific_audit_reason(monkeypatch, decision_kind, reason):
    from management.services.memory.dreaming import service as dreaming

    finish = MagicMock()
    monkeypatch.setattr(dreaming.memory_dreaming_db, "try_scope_lock", lambda *_: nullcontext(True))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "update_audit", MagicMock())
    monkeypatch.setattr(dreaming.memory_dreaming_db, "get_thresholds", lambda *_: {})
    monkeypatch.setattr(dreaming.memory_dreaming_db, "finish_audit", finish)
    service = MemoryDreamingService()
    candidate = SimpleNamespace(memory_id=1, noise=0)
    decision = SimpleNamespace(
        candidate=candidate, promote=decision_kind, score=1.0, reason="test",
        metrics=SimpleNamespace(signal_count=1, context_diversity=1), archive_suggested=False,
    )
    monkeypatch.setattr(service, "_eligible_source_records", lambda *_: [])
    monkeypatch.setattr(service, "_run_light", lambda *_: {})
    monkeypatch.setattr(service, "_run_rem", lambda *_: [] if decision_kind is None else [candidate])
    monkeypatch.setattr(dreaming.memory_long_term_db, "get_active", lambda *_: {"evidence_ids": ["1"]})
    monkeypatch.setattr(dreaming, "select_candidates", lambda *_args, **_kwargs: [] if decision_kind is None else [decision])

    result = service.run(tenant_id="t", user_id="u", agent_id="__user__", run_id=5)
    assert result["status"] == "completed"
    assert result["reason"] == reason
    assert finish.call_args.kwargs["reason"] == reason


@pytest.mark.parametrize(("days_since_checkpoint", "lookback"), [(1, 1), (10, 7)])
def test_dreaming_window_uses_latest_successful_boundary_and_keeps_scoring_window(
    monkeypatch, days_since_checkpoint, lookback,
):
    from management.services.memory.dreaming import service as dreaming

    now = datetime(2026, 12, 17, 12)
    prior = now - timedelta(days=days_since_checkpoint)
    monkeypatch.setattr(dreaming, "_utcnow", lambda: now)
    monkeypatch.setattr(dreaming.memory_dreaming_db, "read_evidence_checkpoint", lambda *_: (prior, {8}))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "try_scope_lock", lambda *_: nullcontext(True))
    monkeypatch.setattr(dreaming.memory_dreaming_db, "update_audit", MagicMock())
    monkeypatch.setattr(dreaming.memory_dreaming_db, "get_thresholds", MagicMock(return_value={}))
    finish = MagicMock(return_value=True)
    monkeypatch.setattr(dreaming.memory_dreaming_db, "finish_audit", finish)
    stats = MagicMock(return_value=[])
    monkeypatch.setattr(dreaming.memory_retrieval_hit_db, "aggregate_dreaming_stats", stats)
    service = MemoryDreamingService()
    read = MagicMock(return_value=[])
    monkeypatch.setattr(service, "_eligible_source_records", read)

    service.run(tenant_id="t", user_id="u", agent_id="7", run_id=10)

    read.assert_called_once_with("t", "u", "7", (now - timedelta(days=lookback), now), {8})
    stats.assert_called_once_with("t", "u", "7", since=now - timedelta(days=7), through=now, memory_ids=[])
    assert finish.call_args.kwargs["evidence_through"] == now
