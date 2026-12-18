# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from contextlib import nullcontext
from datetime import date
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from contracts.conversation import MessageSource
from infrastructure.rdb import compaction_outbox, conversation_turn_metrics
from ops.monitoring.compaction import accumulate_compaction, summarize_compaction


@pytest.fixture
def turn():
    return SimpleNamespace(
        reference=SimpleNamespace(run_id="root", conversation_id=9),
        tenant_id="tenant", user_id="owner", assistant_message_id=11, message_source=MessageSource.CHAT,
    )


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
    row = SimpleNamespace(payload=fact.model_dump(mode="json"))
    session = mocker.Mock()
    session.scalar.return_value = row
    mocker.patch.object(compaction_outbox, "get_db_session", return_value=nullcontext(session))
    store = mocker.Mock()
    store.enqueue.side_effect = [RuntimeError("unavailable"), None]
    with pytest.raises(RuntimeError, match="unavailable"):
        compaction_outbox.dispatch_compaction(store, ZoneInfo("UTC"))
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
