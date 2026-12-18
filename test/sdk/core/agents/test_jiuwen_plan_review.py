# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Jiuwen proposal detection uses the shared plan form before tool dispatch."""

import json
from types import SimpleNamespace

import pytest

from runtime.agentos.planning import PlanningRun

from nexent.core.agents.cores.jiuwen.clarification import JiuwenClarification, InvalidClarification
from nexent.core.agents.cores.jiuwen.protocol import EXECUTION_TOOL


STEPS = [{"id": "a", "title": "Input", "description": "Verify input"}]


def call(name, value):
    return SimpleNamespace(name=name, arguments=json.dumps(value))


@pytest.mark.parametrize("text", [False, True])
def test_proposal_is_pending_and_revision_is_an_unapproved_action(text):
    control = JiuwenClarification(set(), host_actions=PlanningRun())
    actions = [call(EXECUTION_TOOL, {"code": f"create_plan(title='Check', steps={STEPS!r})"})] if text else [
        call("create_plan", {"title": "Check", "steps": STEPS})]
    form = control.form_for(actions, text_protocol=text)
    assert form is None and not hasattr(control, "plan")
    # Proposal construction and terminal receipt are owned by the backend tool.


@pytest.mark.parametrize("text", [False, True])
def test_explicit_registration_is_not_a_terminal_proposal(text):
    control = JiuwenClarification(set(), host_actions=PlanningRun())
    actions = [call(EXECUTION_TOOL, {"code": f"create_plan(title='Check', steps={STEPS!r}, require_confirmation=False)"})] if text else [
        call("create_plan", {"title": "Check", "steps": STEPS, "require_confirmation": False})]
    assert control.form_for(actions, text_protocol=text) is None
    assert not hasattr(control, "plan")


def test_native_proposal_rejects_sibling_business_call_before_dispatch():
    with pytest.raises(InvalidClarification):
        JiuwenClarification(set(), host_actions=PlanningRun()).form_for([
            call("create_plan", {"title": "Check", "steps": STEPS}), call("write_file", {"path": "bad"})], text_protocol=False)


def test_text_proposal_rejects_mixed_business_code():
    with pytest.raises(InvalidClarification):
        JiuwenClarification(set(), host_actions=PlanningRun()).form_for([
            call(EXECUTION_TOOL, {"code": f"write_file(); create_plan(title='Check', steps={STEPS!r})"})], text_protocol=True)


@pytest.mark.parametrize("text", [False, True])
def test_major_structural_update_rejects_sibling_business_before_dispatch(text):
    arguments = {"title": "Revised", "steps": STEPS}
    calls = ([call(EXECUTION_TOOL, {"code": f"write_file(); update_plan(title='Revised', steps={STEPS!r})"})]
             if text else [call("update_plan", arguments), call("write_file", {"path":"bad"})])
    with pytest.raises(InvalidClarification):
        JiuwenClarification(set(), host_actions=PlanningRun()).form_for(calls, text_protocol=text)


@pytest.mark.parametrize("text", [False, True])
def test_structural_update_preflight_leaves_proposal_to_backend(text):
    calls = ([call(EXECUTION_TOOL, {"code": f"update_plan(title='Revised', steps={STEPS!r})"})]
             if text else [call("update_plan", {"title":"Revised", "steps":STEPS})])
    assert JiuwenClarification(set(), host_actions=PlanningRun()).form_for(calls, text_protocol=text) is None
