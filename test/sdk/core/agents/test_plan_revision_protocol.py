# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Structural plan updates are exclusive current actions, not parsed approvals."""

import pytest

from nexent.core.agents.contracts.planning import (
    build_plan, build_plan_revision, parse_plan_call, parse_plan_update_call,
)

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


@pytest.mark.parametrize("parser,name", [(parse_plan_call, "create_plan"), (parse_plan_update_call, "update_plan")])
@pytest.mark.parametrize(
    "arguments,error",
    [
        ("title='T', steps=[{'id':'a','id':'b','title':'A','description':'D'}]", "Duplicate plan fields"),
        ("title='T'", "required|require title and steps"),
        ("title='T', steps=[], require_confirmation=1", "must be a boolean"),
        ("title='T', steps=" + repr([0] * 4097), "literal data"),
        ("title=" + repr("x" * 32768) + ", steps=[]", "size budget"),
    ],
)
def test_plan_action_limits_fail_closed(parser, name, arguments, error):
    with pytest.raises(ValueError, match=error):
        parser(f"{name}({arguments})")


@pytest.mark.parametrize("status", [None, 1, [], "unknown"])
def test_structural_update_rejects_invalid_status_assertions(status):
    with pytest.raises(ValueError, match="valid plan status"):
        build_plan_revision("Changed", [dict(STEPS[0], status=status)])


def test_structural_update_requires_a_list():
    with pytest.raises(ValueError, match="list of steps"):
        build_plan_revision("Changed", {"a": STEPS[0]})
