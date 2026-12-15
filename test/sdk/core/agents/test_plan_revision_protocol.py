# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Structural plan updates are exclusive current actions, not parsed approvals."""

import pytest

from nexent.core.agents.contracts.planning import build_plan, parse_plan_update_call

STEPS = [{"id": "a", "title": "A", "description": "Verify a"}]


@pytest.mark.parametrize("confirmation", [True, False])
def test_standalone_structural_action_is_literal(confirmation):
    value = parse_plan_update_call(
        f"update_plan(title='Changed', steps={STEPS!r}, require_confirmation={confirmation!r})"
    )
    assert value == {"title": "Changed", "steps": STEPS, "require_confirmation": confirmation}


@pytest.mark.parametrize(
    "code",
    [
        f"write_file(); update_plan(title='Changed', steps={STEPS!r})",
        "alias = update_plan; alias(title='Changed', steps=[])",
        "tools.update_plan(title='Changed', steps=[])",
        "update_plan(title=variable, steps=[])",
        "update_plan(title='Changed', steps=[], require_confirmation='false')",
        "update_plan(**arguments)",
        "from somewhere import update_plan; update_plan(title='Changed', steps=[])",
    ],
)
def test_unsafe_structural_actions_are_rejected(code):
    with pytest.raises((ValueError, TypeError)):
        parse_plan_update_call(code)


def test_progress_retains_the_original_dispatch_path():
    assert parse_plan_update_call("update_plan(step_id=step_id, status='completed')") is None
    assert parse_plan_update_call("print('update_plan in quoted history is only text')") is None


@pytest.mark.parametrize("status", ["pending", "completed", "skipped"])
def test_confirmed_content_carries_only_valid_non_active_status(status):
    plan = build_plan("Confirmed", [dict(STEPS[0], status=status)])
    assert plan.steps[0].status == status
    assert plan.current_step_index == (0 if status == "pending" else 1)
