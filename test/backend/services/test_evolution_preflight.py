# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The preview must predict exactly what will be frozen by start."""

import pytest
from pydantic import ValidationError

from management.services.evolution.preflight import TaskInput, compile_plan, expand_cases


def config(**kw):
    return dict(
        title="Audit", agent_id=2, agent_version_no=7, evaluation_set_id=12, primary_evaluator_id=1, **kw
    )


def freeze(**kw):
    cases = [
        {
            "evaluation_set_case_id": i,
            "session_id": "s" if i < 3 else "t",
            "turn_order": i,
            "inputs": {"question": str(i)},
        }
        for i in (1, 2, 3)
    ]
    targets = [
        dict(component="prompt", field_path="agent_info.prompt", value="sum"),
        dict(
            component="tool_config",
            binding_id=4,
            tool_id=5,
            field_path="params.top_k",
            value=3,
            type="integer",
            min=1,
            max=10,
        ),
    ]
    return compile_plan(TaskInput(**config(**kw)), cases, targets, {"core": "native", "runtime_build": "abc"})


def test_minimum_budget_and_automatic_scope():
    result, snapshot = freeze(max_agent_runs=6)
    assert not result["can_start"] and "budget_insufficient" in result["reasons"]
    result, snapshot = freeze(max_agent_runs=7)
    assert result["can_start"] and result["resolved_components"] == ["prompt", "tool_config"]
    assert len(result["component_options"]) == 7
    assert snapshot["targets"][0]["value"] == "sum" and len(snapshot["targets"]) == 2
    limited, frozen = freeze(max_agent_runs=7, scope_mode="custom", components=["prompt"])
    assert result["config_digest"] != limited["config_digest"]
    assert frozen["resolved_components"] == ["prompt"]


def test_custom_scope_is_a_set_but_never_silently_shrinks():
    def custom(*fields):
        return freeze(scope_mode="custom", components=list(fields))[0]

    assert (
        custom("prompt", "tool_config")["config_digest"] == custom("tool_config", "prompt")["config_digest"]
    )
    assert custom("prompt")["config_digest"] != freeze()[0]["config_digest"]
    invalid = custom("skill_content", "prompt")
    assert not invalid["can_start"] and invalid["resolved_components"] == []


@pytest.mark.parametrize(
    "args",
    [
        {"components": ["prompt"]},
        {"scope_mode": "custom"},
        {"scope_mode": "custom", "components": []},
        {"scope_mode": "custom", "components": ["tool"]},
        {"scope_mode": "custom", "components": ["prompt", "prompt"]},
        {"scope_mode": "custom", "components": ["prompt"], "allow_tool_config": False},
        {"required_evaluator_ids": [1]},
        {"case_ids": []},
        {"max_rounds": 0},
        {"agent_core": "x"},
        {"case_ids": [1], "focus_case_ids": [2]},
    ],
)
def test_ambiguous_or_untrusted_config(args):
    with pytest.raises(ValidationError):
        TaskInput(**config(**args))


def test_prefix_is_executed_but_not_scored_and_focus_never_shrinks_coverage():
    result, state = freeze(case_ids=[2])
    assert result["case_count"] == 1
    assert state["case_ids"] == [2]
    assert state["available_case_count"] == result["available_case_count"] == 3
    assert [r["evaluation_set_case_id"] for r in state["cases"]] == [1, 2]
    assert freeze(focus_case_ids=[2])[1]["case_ids"] == [1, 2, 3]
    assert not freeze(case_ids=[77])[0]["can_start"]
    assert "invalid_case_selection" in freeze(focus_case_ids=[77])[0]["reasons"]
    assert len(expand_cases(freeze()[1]["cases"], [2, 1])) == 2


def test_token_budget_uses_prepared_context_limit():
    options = {"context_budget_snapshot": {"effective_input_limit_tokens": 8192}}
    execution = {"prepared": {"resource": {"evaluation_options": options}}}
    result, _ = compile_plan(
        TaskInput(**config()),
        [{"evaluation_set_case_id": 1}],
        [{"component": "prompt", "field_path": "agent_info.prompt"}],
        execution,
    )
    assert result["token_budget"] == 8192 * result["run_estimate"]


def test_preview_separates_current_coverage_and_unscored_prefixes():
    full, _ = freeze(focus_case_ids=[2])
    assert full["source_case_count"] is None
    assert full["available_case_count"] == full["case_count"] == 3
    assert full["prefix_case_ids"] == []
    subset, _ = freeze(case_ids=[2], max_agent_runs=4)
    assert subset["source_case_count"] is None
    assert subset["case_count"] == 1 and subset["available_case_count"] == 3
    assert subset["prefix_case_ids"] == [1]
    assert subset["baseline_runs"] == 2 and subset["min_agent_runs"] == 5
    assert not subset["can_start"] and "budget_insufficient" in subset["reasons"]


@pytest.mark.parametrize("matches, changed", [(True, False), (True, True), (False, False)])
def test_preview_shows_only_matching_report_count(monkeypatch, matches, changed):
    from unittest.mock import Mock

    from management.services.evolution import context

    request = TaskInput(**config(source_evaluation_id=4, focus_case_ids=[2]))
    cases = [
        {"evaluation_set_case_id": i, "inputs": {"query": str(i)}, "label": {"answer": "ok"}}
        for i in (1, 2, 3)
    ]
    report = {
        "status": "COMPLETED",
        "agent_id": 2,
        "agent_version_no": 7 if matches else 8,
        "evaluation_set_id": 12,
        "progress_total": 2,
        "judge_model_id": 27,
    }
    inputs = Mock(return_value={i + 1: (r["inputs"], r["label"]) for i, r in enumerate(cases[:2])})
    if changed:
        cases[1]["label"] = {"answer": "revised"}
    monkeypatch.setattr(context, "get_evaluation_set", lambda *_: {"name": "ledger"})
    monkeypatch.setattr(context, "get_evaluation_set_cases_all", lambda *_: cases)
    monkeypatch.setattr(context, "get_agent_evaluation", lambda *_: report)
    monkeypatch.setattr(context, "report_inputs", inputs)
    monkeypatch.setattr(
        context,
        "get_evaluator",
        lambda *_: {"status": "PUBLISHED", "score_range_min": 0, "score_range_max": 1},
    )
    loaded, settings, reasons = context.load_evaluation(request, "tenant")
    preview, snapshot = compile_plan(
        request, loaded, [{"component": "prompt", "field_path": "prompt"}], settings, reasons
    )
    assert preview["available_case_count"] == preview["case_count"] == 3
    assert snapshot["available_case_count"] == 3
    if matches:
        assert preview["source_case_count"] == 2
        assert preview["can_start"] is (not changed)
        if changed:
            assert "source_case_changed" in preview["reasons"]
    else:
        assert preview.get("source_case_count") is None and "judge_model_id" not in settings
        assert "source_evaluation_mismatch" in preview["reasons"]
        inputs.assert_not_called()


def test_trace_preview_without_evaluation_does_not_relax_normal_start():
    from management.services.evolution.preflight import TraceInput

    base = dict(title="audit", agent_id=2, agent_version_no=7)
    with pytest.raises(ValidationError):
        TaskInput(**base)
    source = dict(conversation_id=1, assistant_message_id=2, reply_revision=1, feedback_revision=0)
    issue = dict(cause="missing check", expected="check currency", verification="verify units",
                 evidence=[dict(trajectory_id="run", node_id="call", trace_id="t", span_id="s")])
    args = dict(base, trace_sources=[source], issues=[issue])
    request = TraceInput(**args)
    result, snapshot = compile_plan(request, [], [dict(component="prompt", field_path="p", value="x")], {})
    assert result["can_start"] and result["validation_missing"] and not snapshot["case_ids"]
    assert snapshot["origin"] == "trace" and result["baseline_runs"] == 0
    for bad in (dict(issues=[]), dict(scope_mode="custom", components=[]),
                dict(allow_tool_config=True, components=["prompt"]), dict(trace_sources=[])):
        with pytest.raises(ValidationError):
            TraceInput(**{**args, **bad})


def test_automatic_rule_needs_a_unique_name_and_process_checks_must_use_events(monkeypatch):
    from types import SimpleNamespace
    from management.db.evaluation import evaluator
    from management.services.evolution.context import matching_rule
    from management.services.evaluation.standards import process_only

    request = SimpleNamespace(issues=[SimpleNamespace(verification="calls")], primary_evaluator_id=None,
                              required_evaluator_ids=[], cases=[1])
    rules = [dict(name="calls", evaluator_id=23)]
    monkeypatch.setattr(evaluator, "list_evaluators", lambda *args, **kwargs: rules)
    assert matching_rule(request, "tenant") == rules[0]
    rules.append(dict(name="calls", evaluator_id=24))
    assert not matching_rule(request, "tenant")
    prefix = "def evaluate(query, expected, actual, events): return "
    assert process_only(prefix + "len(events)")
    assert not process_only(prefix + "len(events) and actual == expected")
    assert not process_only(prefix + "1")


def test_script_scope_automatic_and_custom():
    target = dict(component="skill_script", field_path="scripts/fee.py", binding_id=9, skill_id=8,
                  name="fee", value="print(30)")
    cases = [dict(evaluation_set_case_id=i, inputs={"query": str(i)}) for i in (1, 2)]
    disabled, snapshot = compile_plan(TaskInput(**config(scope_mode="custom", components=["prompt"])), cases, [target], {})
    assert not snapshot["targets"] and "print(30)" not in str(disabled)
    enabled, snapshot = compile_plan(TaskInput(**config()), cases, [target], {})
    assert snapshot["targets"] == [target] and "print(30)" not in str(enabled)
    assert enabled["config_digest"] != disabled["config_digest"]
    with pytest.raises(ValidationError):
        TaskInput(**config(scope_mode="custom", components=["prompt"], allow_skill_script=False))


def test_default_sandbox_policy_and_explicit_restrictions(monkeypatch):
    from contracts.constants import environment
    from management.services.evolution.context import script_sandbox_available

    monkeypatch.setattr(environment, "NEXENT_SANDBOX_ENABLED", True)
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_PROVIDER", "docker")
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_DEFAULT_LEVEL", "docker")
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_NETWORK_DISABLED", True)
    assert script_sandbox_available({"sandbox_policy": None})
    assert not script_sandbox_available({"sandbox_policy": {"level": "local"}})
    assert not script_sandbox_available({"sandbox_policy": {"level": "docker", "network_disabled": False}})
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_ENABLED", False)
    assert not script_sandbox_available({"sandbox_policy": {"level": "docker"}})


def test_shared_case_standards_check_each_evaluator():
    from management.services.evaluation.standards import case_issue
    from nexent.core.agents.evaluation.scoring import judge_reference

    process = {"evaluator_type": "code", "code": "def evaluate(q,e,a,events): return len(events)"}
    exact = {"evaluator_type": "code", "code": "def evaluate(q,e,a,events): return e == a"}
    judge = {"evaluator_type": "llm", "prompt": "{{expected}} vs {{actual}}"}
    row = {"source_ref": {"reviewed_by": "user", "reviewed_at": "now"}, "label": {"answer": ""}}
    assert case_issue(row, [process]) is None
    assert case_issue(row, [process, judge]) == "verified_answer_required"
    assert case_issue(row, []) == "verified_answer_required"
    row["label"]["requirements"] = ["  ", " match currency "]
    assert case_issue(row, [judge, process]) is None
    assert case_issue(row, [judge, exact]) == "verified_answer_required"
    assert case_issue(row, [{**judge, "prompt": "{{actual}}"}]) == "verified_answer_required"
    assert judge_reference("", row["label"]["requirements"]) == "match currency"
    row["label"]["answer"] = "12"
    assert case_issue(row, [judge, exact]) is None
    assert judge_reference("12", row["label"]["requirements"]) == "12\nmatch currency"
    row["source_ref"].pop("reviewed_by")
    assert case_issue(row, [judge]) == "unreviewed_case"
