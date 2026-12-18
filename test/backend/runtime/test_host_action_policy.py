# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Backend current-action policy is pure and independent of user approval inference."""

import ast
from copy import deepcopy
from pathlib import Path

import pytest

from runtime.agentos.planning import PlanningRun


STEPS = [{"id": "a", "title": "A", "description": "Verify A", "status": "completed"},
         {"id": "b", "title": "B", "description": "Write B"}]


def test_sdk_has_no_product_plan_policy_module_or_plan_specific_adapter_imports():
    root = Path(__file__).resolve().parents[3]
    assert not (root / "sdk/nexent/core/agents/contracts/planning.py").exists()
    for relative in ["sdk/nexent/core/agents/cores/jiuwen/clarification.py",
                     "sdk/nexent/core/agents/cores/smolagents/core_agent.py"]:
        tree = ast.parse((root / relative).read_text(encoding="utf-8"))
        assert not any(isinstance(node, ast.ImportFrom) and node.module in {
            "nexent.core.agents.contracts.planning", "tool_collection.mcp.plan_policy"
        } for node in ast.walk(tree))


@pytest.mark.parametrize("operation", ["create_plan", "update_plan"])
def test_backend_classifies_current_literal_actions_without_registering_or_mutating(operation):
    context = PlanningRun()
    source = deepcopy(STEPS)
    action = context.classify_code_action(
        f"{operation}(title='Review', steps={source!r}, require_confirmation=False)"
    )
    assert action.requires_interaction is False
    assert action.tool_name == operation
    assert action.arguments == {"title": "Review", "steps": source, "require_confirmation": False}
    assert source == STEPS
    assert context.current_plan is None
    assert not context._issued and not context._events


@pytest.mark.parametrize("code", ["business()", "update_plan(step_id=step, status='completed')",
                                  "print('create_plan is merely text')"])
def test_nonexclusive_actions_keep_the_original_dispatch_path(code):
    assert PlanningRun().classify_code_action(code) is None


@pytest.mark.parametrize("code", [
    "business(); create_plan(title='T', steps=[])",
    "alias = create_plan; alias(title='T', steps=[])",
    "create_plan(title=variable, steps=[])",
    "update_plan(title='T', steps=history[-1])",
])
def test_unsafe_current_host_actions_are_rejected_before_dispatch(code):
    with pytest.raises((ValueError, TypeError)):
        PlanningRun().classify_code_action(code)


@pytest.mark.parametrize("text_protocol", [False, True])
def test_native_and_text_exclusive_calls_use_one_backend_policy(text_protocol):
    context = PlanningRun()
    arguments = {"title": "T", "steps": deepcopy(STEPS), "require_confirmation": False}
    call = ("python", {"code": f"create_plan(title='T', steps={STEPS!r}, require_confirmation=False)"}) if text_protocol else ("create_plan", arguments)
    before = deepcopy(call)
    assert context.validate_host_calls([call], text_protocol=text_protocol,
        execution_tool="python", native_execution_tool="native_python") is True
    assert call == before
    assert context.current_plan is None and not context._issued


@pytest.mark.parametrize("calls,text_protocol,reason", [
    ([("create_plan", {"title": "T", "steps": STEPS}), ("business", {})], False, "plan_mixed_actions"),
    ([("create_plan", {"title": "T", "steps": STEPS})], True, "plan_call_invalid"),
    ([("create_plan", {"title": "T", "steps": STEPS, "require_confirmation": 1})], False, "plan_confirmation_invalid"),
    ([("create_plan", {"title": "T", "steps": STEPS, "unexpected": 1})], False, "plan_call_invalid"),
    ([("native_python", {"code": f"create_plan(title='T', steps={STEPS!r})"})], False, "plan_mode_mismatch"),
])
def test_backend_rejects_unsafe_batches_with_controlled_reasons(calls, text_protocol, reason):
    context = PlanningRun()
    with pytest.raises(ValueError) as found:
        context.validate_host_calls(calls, text_protocol=text_protocol,
            execution_tool="python", native_execution_tool="native_python")
    assert getattr(found.value, "reason", None) == reason
    assert context.current_plan is None and not context._issued


def test_ordinary_native_progress_and_business_batches_are_not_reclassified():
    context = PlanningRun()
    assert context.validate_host_calls([
        ("update_plan", {"step_id": "a", "status": "completed"}), ("business", {})
    ], text_protocol=False, execution_tool="python", native_execution_tool="native_python") is False


@pytest.mark.parametrize("operation", ["create_plan", "update_plan"])
def test_backend_marks_review_actions_as_requiring_generic_interaction(operation):
    action = PlanningRun().classify_code_action(f"{operation}(title='Review', steps={STEPS!r})")
    assert action.requires_interaction is True
