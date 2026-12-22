# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from dataclasses import replace
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from contracts.monitoring.facts import ModelFact
from nexent.monitor import AgentRunMetadata, agent_monitoring_context
from nexent.monitor import model_fact
from ops.services.monitoring.model import accumulate_model, accumulate_model_views
from ops.services.monitoring.token_usage import summarize_token_usage


@pytest.mark.parametrize(("source", "reference", "user"), [
    ("interactive", None, "owner"),
    ("scheduled_task", "23", None),
    ("api_key", None, None),
    ("system", None, None),
    (None, None, None),
])
def test_model_attempt_uses_root_origin_and_never_uses_key_or_task_owner(mocker, source, reference, user):
    sink = mocker.Mock()
    mocker.patch.object(model_fact, "get_fact_sink", return_value=sink)
    root = AgentRunMetadata(
        tenant_id="tenant", user_id="owner", monitoring_root_run_id="root",
        monitoring_run_id="root", monitoring_initiator_source=source, monitoring_initiator_source_id=reference,
    )
    profile = SimpleNamespace(outlet_id=7, identity=SimpleNamespace(tenant_id="provider-tenant", model_type="llm"))
    request = SimpleNamespace(purpose="agent", request_id="physical-request", run_id="root")
    with agent_monitoring_context(replace(root, agent_id=21, monitoring_run_id="child")):
        first = model_fact.AttemptObservation(request, profile, 1)
        retry = model_fact.AttemptObservation(request, profile, 2)
        for observation in (first, retry):
            observation.dispatch()
            observation.finish()
    terminal = [ModelFact.model_validate(call.args[0]) for call in sink.call_args_list
                if call.args[0]["record_revision"] == 2]
    assert len({fact.fact_id for fact in terminal}) == 2
    assert all((fact.tenant_id, fact.root_run_id, fact.agent_run_id) == ("tenant", "root", "child")
               for fact in terminal)
    assert all((fact.initiator_source, fact.initiator_source_id, fact.initiator_user_id)
               == (source, reference, user) for fact in terminal)


def test_model_fact_rejects_personal_attribution_from_a_key():
    with pytest.raises(ValidationError, match="verified interactive"):
        ModelFact.model_validate({
            "tenant_id": "tenant", "fact_id": "request", "call_context_id": "call",
            "model_type": "llm", "started_at": "2026-12-15T00:00:00Z", "record_revision": 1, "outcome": "started",
            "initiator_source": "api_key", "initiator_user_id": "key-creator",
        })


def test_usage_projection_preserves_legacy_model_totals_and_missing_usage():
    day = {"tenant_id": "tenant", "fact_kind": "model", "statistic_date": "2026-12-15",
           "model_type": "llm", "outcome": "succeeded", "ended_at": "seen"}
    facts = [
        {**day, "initiator_source": "interactive", "initiator_user_id": "a", "total_tokens": 0},
        {**day, "initiator_source": "scheduled_task", "initiator_source_id": "2", "total_tokens": 15,
         "input_tokens": 12, "output_tokens": 3},
        {**day, "input_tokens": 10},
        {**day, "outcome": "started", "ended_at": None},
    ]
    partition = list(accumulate_model_views(iter(facts)))
    assert [(key, row) for key, row in partition if row["fact_kind"] == "model"] == list(accumulate_model(facts))
    usage_rows = [row for _, row in partition if row["fact_kind"] == "model_usage"]
    summary = summarize_token_usage(usage_rows)
    assert summary["total"] == {"input_tokens": "22", "output_tokens": "3", "total_tokens": "15",
                                "request_count": 4, "eligible_request_count": 3,
                                "reported_request_count": 2, "reporting_coverage": 2 / 3}
    assert summary["sources"]["interactive"]["total_tokens"] == "0"
    assert summary["sources"]["unknown"]["input_tokens"] == "10"
    assert summary["sources"]["unknown"]["output_tokens"] is None
    assert summary["sources"]["unknown"]["total_tokens"] is None
    assert "initiator_user_id" not in str(summary)
    assert summarize_token_usage([])["total"]["total_tokens"] is None
    assert summarize_token_usage([], covered=True)["total"]["total_tokens"] == "0"


def test_usage_projection_retains_reported_zero_and_output_without_total():
    day = {"tenant_id": "tenant", "fact_kind": "model", "statistic_date": "2026-12-15",
           "model_type": "llm", "outcome": "succeeded", "ended_at": "seen"}
    facts = [{**day, "input_tokens": 0}, {**day, "output_tokens": 4}, day]
    rows = [row for _, row in accumulate_model_views(iter(facts)) if row["fact_kind"] == "model_usage"]
    summary = summarize_token_usage(rows)
    assert summary["total"] == {
        "input_tokens": "0", "output_tokens": "4", "total_tokens": None, "request_count": 3,
        "eligible_request_count": 3, "reported_request_count": 0, "reporting_coverage": 0,
    }
