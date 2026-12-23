# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from contextlib import nullcontext
from datetime import date, datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from contracts.conversation.messages import MessageSource
from contracts.monitoring.facts import CompactionFact
from infrastructure.rdb import compaction_outbox, conversation_turn_metrics
from ops.services.monitoring import compaction
from ops.services.monitoring.compaction import accumulate_compaction, summarize_compaction


@pytest.fixture
def turn():
    return SimpleNamespace(
        reference=SimpleNamespace(run_id="root", conversation_id=9),
        tenant_id="tenant", user_id="owner", assistant_message_id=11, message_source=MessageSource.CHAT,
    )


@pytest.mark.parametrize(("overrides", "message"), [
    pytest.param({"fact_id": "other"}, "must match the completed root run", id="fact-id-mismatch"),
    pytest.param({"call_context_id": "other"}, "must match the completed root run", id="call-context-mismatch"),
    pytest.param({"applied_count": 0}, "require an applied reduction", id="no-applied-compaction"),
    pytest.param({"before_tokens": None}, "require an applied reduction", id="missing-before-tokens"),
    pytest.param({"after_tokens": None}, "require an applied reduction", id="missing-after-tokens"),
    pytest.param({"after_tokens": 20}, "require an applied reduction", id="unchanged-token-count"),
    pytest.param({"after_tokens": 21}, "require an applied reduction", id="increased-token-count"),
])
def test_compaction_fact_rejects_invalid_payload(overrides, message):
    payload = {
        "tenant_id": "tenant",
        "fact_id": "root",
        "call_context_id": "root",
        "root_run_id": "root",
        "agent_id": 42,
        "started_at": "2026-12-14T17:00:00Z",
        "record_revision": 1,
        "outcome": "succeeded",
        "applied_count": 1,
        "before_tokens": 20,
        "after_tokens": 10,
    }
    with pytest.raises(ValidationError, match=message):
        CompactionFact.model_validate({**payload, **overrides})


def test_published_count_uses_confirmed_checkpoint_and_original_start(turn, mocker):
    payload = {
        "schema_version": 1, "run_id": "root", "usage": {"coverage": {}},
        "context": {"checkpoint_before_tokens": 20, "checkpoint_used_tokens": 10},
        "compaction": {"applied_count": 0},
        "ops_compaction_scope": {"agent_id": 42, "execution_started_at": "2026-12-14T17:00:00+00:00"},
    }
    unit = SimpleNamespace(unit_type="turn_metrics_pending", unit_content=json.dumps(payload))
    checkpoint = SimpleNamespace(unit_type="history_summary")
    session = mocker.Mock()
    session.scalar.return_value = SimpleNamespace(status="completed")
    session.scalars.return_value.all.return_value = [unit, checkpoint]
    mocker.patch.object(conversation_turn_metrics, "get_db_session", return_value=nullcontext(session))
    mocker.patch.object(conversation_turn_metrics, "OPS_MONITORING_ENABLED", True)
    enqueue = mocker.patch.object(conversation_turn_metrics, "enqueue_compaction")

    canonical = conversation_turn_metrics.finalize_turn_metrics(turn)
    assert canonical["compaction"]["applied_count"] == 1
    assert "ops_compaction_scope" not in canonical
    fact = enqueue.call_args.args[1]
    assert (fact.agent_id, fact.fact_id, fact.applied_count) == (42, "root", 1)
    assert (fact.before_tokens, fact.after_tokens) == (20, 10)
    assert fact.statistic_day(ZoneInfo("Asia/Shanghai")) == date(2026, 12, 15)
    assert conversation_turn_metrics.finalize_turn_metrics(turn) == canonical
    enqueue.assert_called_once()


@pytest.mark.parametrize("count,scope,valid", [
    (0, {"agent_id": 2, "execution_started_at": "2026-12-14T17:00:00Z"}, True),
    (None, {"agent_id": 2, "execution_started_at": "2026-12-14T17:00:00Z"}, False),
    (2, None, False),
    (2, {"agent_id": 2, "execution_started_at": "2026-12-14T17:00:00"}, False),
])
def test_known_counts_require_verifiable_root_metadata(turn, count, scope, valid):
    fact = compaction_outbox.compaction_fact(
        turn, {"ops_compaction_scope": scope}, {"run_id": "root", "compaction": {"applied_count": count}},
    )
    assert (fact is not None) == valid
    if fact is not None:
        assert fact.applied_count == 0


def test_failed_handoff_keeps_entry_and_retry_uses_same_id(turn, mocker):
    scope = {"agent_id": 2, "execution_started_at": "2026-12-14T17:00:00Z"}
    fact = compaction_outbox.compaction_fact(
        turn, {"ops_compaction_scope": scope}, {"run_id": "root", "compaction": {"applied_count": 2}},
    )
    row = SimpleNamespace(payload=fact.model_dump(mode="json"), tenant_id=fact.tenant_id, run_id=fact.fact_id,
                          attempt_count=0)
    session = mocker.Mock()
    session.scalar.return_value = row
    mocker.patch.object(compaction_outbox, "get_db_session", return_value=nullcontext(session))
    store = mocker.Mock()
    store.enqueue.side_effect = [RuntimeError("unavailable"), None]
    assert compaction_outbox.dispatch_compaction(store, ZoneInfo("UTC"))
    assert row.attempt_count == 1
    session.delete.assert_not_called()
    assert compaction_outbox.dispatch_compaction(store, ZoneInfo("UTC"))
    assert store.enqueue.call_args_list[0] == store.enqueue.call_args_list[1]
    session.delete.assert_called_once_with(row)


def test_range_ratio_uses_merged_counts_and_preserves_true_zero():
    dimensions = {"tenant_id": "tenant", "fact_kind": "compaction", "agent_id": 2}
    facts = [
        {**dimensions, "statistic_date": "2026-12-14", "applied_count": 0},
        {**dimensions, "statistic_date": "2026-12-14", "applied_count": 1, "before_tokens": 100, "after_tokens": 50},
        {**dimensions, "statistic_date": "2026-12-15", "applied_count": 2, "before_tokens": 900, "after_tokens": 810},
        {**dimensions, "statistic_date": "2026-12-15", "applied_count": 1},
    ]
    rows = list(dict(accumulate_compaction(facts)).values())
    assert summarize_compaction(rows) == {
        "known_turn_count": 4, "compressed_turn_count": 3, "applied_count": 4, "compressed_turn_rate": 0.75,
        "savings_sample_count": 2, "token_savings_amount": "140", "token_savings_rate": 0.14,
    }
    legacy = summarize_compaction([{"known_turn_count": 2, "compressed_turn_count": 0, "applied_count": 0}])
    assert legacy["compressed_turn_rate"] == 0
    assert legacy["applied_count"] == 0
    assert legacy["savings_sample_count"] == 0
    assert legacy["token_savings_amount"] is None
    assert legacy["token_savings_rate"] is None
    empty = summarize_compaction([])
    assert empty["applied_count"] is None
    assert empty["token_savings_amount"] is None
    assert empty["token_savings_rate"] is None


@pytest.mark.parametrize("before,after", [(0, 0), (10, 10), (10, 11), (None, 8), (2**63, 1)])
def test_invalid_estimates_preserve_the_applied_count(turn, before, after):
    scope = {"agent_id": 2, "execution_started_at": "2026-12-14T17:00:00Z"}
    fact = compaction_outbox.compaction_fact(turn, {"ops_compaction_scope": scope}, {
        "run_id": "root", "compaction": {"applied_count": 2, "latest": {"before_tokens": before, "after_tokens": after}},
    })
    assert (fact.applied_count, fact.before_tokens, fact.after_tokens) == (2, None, None)

@pytest.mark.parametrize("tenant", ["tenant", None])
def test_reads_published_compaction_with_resource_and_coverage_scope(mocker, tenant):
    day = date(2026, 12, 15)
    start = datetime(2026, 12, 15, tzinfo=timezone.utc)
    scope = mocker.patch.object(compaction, "group_scope_ids", return_value={7} if tenant else None)
    catalog = mocker.patch.object(compaction, "agent_catalog_tenants", return_value={"tenant"})
    state = {"tenant_id": "tenant", "statistic_date": day, "source_revision": 2,
             "published_source_revision": 2, "publish_id": "pub", "source_snapshot_at": start}
    row = {"tenant_id": "tenant", "statistic_date": str(day), "agent_id": 7, "known_turn_count": 4,
           "compressed_turn_count": 1, "applied_count": 2, "savings_sample_count": 1,
           "compaction_before_tokens_sum": 100, "compaction_after_tokens_sum": 40}
    point = mocker.Mock()
    point.documents.return_value = [row]
    service = mocker.Mock(zone=ZoneInfo("UTC"))
    service.publication_snapshot.return_value = nullcontext(([state], point))
    service.store.coverage_starts.return_value = {"tenant": start}
    service.store.has_failed_batches.return_value = False

    result = compaction.read_compaction(service, tenant=tenant, start=day, end=day, agent_id=7,
                                       resource_group=3 if tenant else None)
    assert result["data"] == {"known_turn_count": 4, "compressed_turn_count": 1, "applied_count": 2,
                              "compressed_turn_rate": 0.25, "savings_sample_count": 1,
                              "token_savings_amount": "60", "token_savings_rate": 0.6,
                              "sample_dates": [str(day)]}
    assert result["coverage_state"] == "covered"
    assert result["is_stale"] is False
    scope.assert_called_once_with(tenant, "agent", 3 if tenant else None)
    if tenant:
        catalog.assert_not_called()
    else:
        catalog.assert_called_once_with(7)
    assert service.publication_snapshot.call_args.args == (tenant, "compaction", day, day)
    filters = point.documents.call_args.args[0]["bool"]["filter"]
    assert {"term": {"agent_id": 7}} in filters
    assert ({"terms": {"agent_id": [7]}} in filters) is bool(tenant)


def test_empty_global_compaction_does_not_query_agent_catalog(mocker):
    day = date(2026, 12, 15)
    catalog = mocker.patch.object(compaction, "agent_catalog_tenants")
    service = mocker.Mock(zone=ZoneInfo("UTC"))
    service.publication_snapshot.return_value = nullcontext(([], None))
    service.store.has_failed_batches.return_value = False
    result = compaction.read_compaction(service, tenant=None, start=day, end=day)
    assert result["coverage_state"] == "uncovered"
    assert result["data"]["sample_dates"] == []
    assert result["data"]["compressed_turn_rate"] is None
    catalog.assert_not_called()
