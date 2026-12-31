# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Agent usage reads only attributed model publications with model Token semantics."""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from ops.services.monitoring import agent_tokens
from ops.services.monitoring.model import ModelFact, accumulate_model


DAY = date(2026, 11, 19)
PREVIOUS = DAY - timedelta(days=1)
MIDNIGHT = datetime.combine(PREVIOUS, datetime.min.time(), timezone.utc)


def model_day(agent_id, run_id, day, usage=None, tenant="a"):
    fact = ModelFact.model_validate({
        "tenant_id": tenant, "fact_id": f"{agent_id}-{day}-{run_id}", "call_context_id": "request",
        "model_id": 7, "model_type": "llm", "agent_id": agent_id, "agent_run_id": run_id,
        "started_at": datetime.combine(day, datetime.min.time(), timezone.utc),
        "record_revision": 2, "outcome": "succeeded", **(usage or {}),
    }).document(ZoneInfo("UTC"))
    (_, row), = accumulate_model([fact])
    return row


@pytest.fixture
def publication(monkeypatch):
    rows = [
        model_day(21, "root", PREVIOUS, dict(input_tokens=10, output_tokens=2, total_tokens=12)),
        model_day(21, "root", DAY, dict(input_tokens=20, output_tokens=3, total_tokens=23)),
        model_day(22, "child", PREVIOUS, dict(input_tokens=100, output_tokens=0, total_tokens=100)),
        model_day(22, "child-missing", DAY),
        model_day(24, "token-only", DAY, dict(input_tokens=0, output_tokens=0, total_tokens=0)),
        model_day(None, "orphan", DAY, dict(total_tokens=999)),
        model_day(21, None, DAY, dict(total_tokens=999)),
    ]
    states = [{"tenant_id": "a", "statistic_date": day, "publish_id": "published",
               "source_revision": 3, "published_source_revision": 3, "source_snapshot_at": MIDNIGHT}
              for day in (PREVIOUS, DAY)]
    store = Mock()
    store.coverage_starts.return_value = {"a": MIDNIGHT}
    store.failed_batch_tenants.return_value = set()
    service = SimpleNamespace(store=store, zone=ZoneInfo("UTC"))
    reader = Mock(side_effect=lambda *_, **__: (rows, states, [state for state in states if state["publish_id"]]))
    monkeypatch.setattr(agent_tokens, "_read_published_rows", reader)
    return service, rows, states, reader


def read(publication):
    return agent_tokens.read_agent_tokens(publication[0], tenant="a", start=PREVIOUS, end=DAY,
                                          groups=[12, 13], agent_id=None,
                                          identities={("a", 21), ("a", 22), ("a", 23)})


def test_global_current_tenant_without_model_coverage_remains_unknown(publication):
    result = agent_tokens.read_agent_tokens(publication[0], tenant=None, start=PREVIOUS, end=DAY,
                                            groups=[], agent_id=None, identities={("a", 21), ("b", 21)})
    assert result.status["coverage_state"] == "partial"
    assert result.agents["b", 21]["tokens"]["total_tokens"] is None
    assert result.agents["b", 21]["token_status"]["coverage_state"] == "uncovered"
    assert result.agents["a", 21]["token_status"]["coverage_state"] == "covered"


def test_empty_global_selection_and_storage_errors_keep_existing_contract(publication):
    service, rows, states, _ = publication
    rows.clear()
    states.clear()
    result = agent_tokens.read_agent_tokens(
        service, tenant=None, start=PREVIOUS, end=DAY, groups=[], agent_id=None, identities=set(),
    )
    assert result.tokens["total_tokens"] is None
    assert result.status == {"data_as_of": None, "coverage_state": "uncovered", "is_stale": False}
    service.store.failed_batch_tenants.assert_called_once_with(set(), "model", PREVIOUS, DAY)
    service.store.failed_batch_tenants.side_effect = RuntimeError("database unavailable")
    with pytest.raises(RuntimeError, match="database unavailable"):
        read(publication)
