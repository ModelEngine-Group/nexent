# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Plan tool boundaries, terminal review, state transitions and failure reporting."""

import importlib.util
import json
from pathlib import Path
from threading import RLock
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from nexent.core.agents.contracts.planning import advance_plan, build_plan, parse_plan_call, plan_form
from nexent.core.agents.cores.smolagents.output_protocol import RuntimeFinalAnswer
from tool_collection.mcp.plan_tools import CreatePlanTool, PlanStatus, UpdatePlanTool


@pytest.fixture
def steps():
    return [{'id': f'step-{i}', 'title': f'Task {i}', 'description': f'Produce result {i}'} for i in range(3)]


class Owner:
    def __init__(self):
        self.current_plan = None
        self._plan_lock = RLock()
        self._plan_recoverable = True
        self.saved = []

    def created(self, plan):
        self.current_plan = plan

    def updated(self, plan, step_id, status):
        self.current_plan = plan

    def _save_plan_checkpoint(self):
        self.saved.append(self.current_plan.model_dump())

    def _propose_plan(self, plan):
        assert all(step.status == 'pending' for step in plan.steps)
        raise RuntimeFinalAnswer(plan, 'clarification')


def tools():
    owner = Owner()
    observer = MagicMock()
    create = CreatePlanTool(observer=observer, on_plan_created=owner.created, plan_repo=None)
    update = UpdatePlanTool(observer=observer, on_step_updated=owner.updated, plan_repo=None)
    return owner, observer, create, update


def test_default_is_terminal_proposal_without_registering_or_saving(steps):
    owner, observer, create, _ = tools()
    with pytest.raises(RuntimeFinalAnswer) as result:
        create.forward('Review', steps)
    assert result.value.source == 'clarification'
    assert owner.current_plan is None and not owner.saved
    observer.add_message.assert_not_called()


def test_confirmed_registration_saves_emits_and_does_not_end_turn(steps):
    owner, observer, create, _ = tools()
    result = create.forward('Confirmed', steps, require_confirmation=False)
    assert result['plan_id'] == owner.current_plan.plan_id
    assert result['step_count'] == 3
    assert [step.status for step in owner.current_plan.steps] == ['in_progress', 'pending', 'pending']
    assert owner.saved[-1] == owner.current_plan.model_dump()
    assert json.loads(observer.add_message.call_args.args[2])['plan_id'] == result['plan_id']


def test_complete_advances_before_snapshot_and_emits_both_changes(steps):
    owner, observer, create, update = tools()
    create.forward('Confirmed', steps, require_confirmation=False)
    observer.reset_mock()
    result = update.forward('step-0', 'completed')
    assert result['previous_status'] == 'in_progress'
    assert [step.status for step in owner.current_plan.steps] == ['completed', 'in_progress', 'pending']
    assert owner.current_plan.current_step_index == 1
    assert owner.saved[-1] == owner.current_plan.model_dump()
    assert [json.loads(call.args[2]) for call in observer.add_message.call_args_list] == [
        {'step_id': 'step-0', 'status': 'completed'}, {'step_id': 'step-1', 'status': 'in_progress'}]


def test_duplicate_is_noop_and_all_terminal_index_is_length(steps):
    owner, observer, create, update = tools()
    create.forward('Confirmed', steps, require_confirmation=False)
    update.forward('step-0', 'completed')
    saved = len(owner.saved)
    observer.reset_mock()
    update.forward('step-0', 'completed')
    assert len(owner.saved) == saved
    observer.add_message.assert_not_called()
    update.forward('step-1', 'skipped')
    update.forward('step-2', 'completed')
    assert owner.current_plan.current_step_index == len(steps)
    assert owner.saved[-1]['current_step_index'] == len(steps)


@pytest.mark.parametrize('step,status', [('missing', 'completed'), ('step-1', 'in_progress'),
                                        ('step-0', 'pending'), ('step-0', 'bad')])
def test_invalid_transition_has_no_side_effect(steps, step, status):
    owner, observer, create, update = tools()
    create.forward('Confirmed', steps, require_confirmation=False)
    before = owner.current_plan.model_dump()
    observer.reset_mock()
    with pytest.raises(ValueError):
        update.forward(step, status)
    assert owner.current_plan.model_dump() == before
    assert len(owner.saved) == 1
    observer.add_message.assert_not_called()


def test_terminal_regression_rejected(steps):
    owner, _, create, update = tools()
    create.forward('Confirmed', steps, require_confirmation=False)
    update.forward('step-0', 'completed')
    with pytest.raises(ValueError):
        update.forward('step-0', 'in_progress')


def test_missing_plan_requires_registration_not_history_guess():
    _, _, _, update = tools()
    with pytest.raises(RuntimeError, match='No active plan'):
        update.forward('old-step', 'completed')


def test_observer_failure_disables_recovery_and_is_not_silently_successful(steps):
    owner, observer, create, update = tools()
    create.forward('Confirmed', steps, require_confirmation=False)
    observer.add_message.side_effect = RuntimeError('journal unavailable')
    with pytest.raises(RuntimeError):
        update.forward('step-0', 'completed')
    assert not owner._plan_recoverable
    assert owner.saved[-1]['current_step_index'] == 1


@pytest.mark.parametrize('steps', [[], 'not-list', [None], [{'id':'x'}],
    [{'id':'x','title':'','description':'d'}],
    [{'id':'x','title':'t','description':'d','status':'in_progress'}],
    [{'id':'x','title':'t','description':'d'}]*2])
def test_invalid_plan_content_rejected(steps):
    with pytest.raises(ValueError):
        build_plan('Plan', steps)


def test_one_step_allowed_but_size_and_count_are_bounded(steps):
    assert len(build_plan('Plan', steps[:1]).steps) == 1
    with pytest.raises(ValueError):
        build_plan('Plan', [dict(steps[0], description='中'*8000)])
    with pytest.raises(ValueError):
        build_plan('Plan', [dict(steps[0], id=str(i)) for i in range(33)])


@pytest.mark.parametrize('prefix,suffix', [('record(); ', ''), ('', '; record()'), ('try:\n    ', '\nexcept: pass')])
def test_mixed_proposal_cannot_execute_business(prefix, suffix, steps):
    with pytest.raises(ValueError):
        parse_plan_call(prefix + f"create_plan(title='T', steps={steps!r})" + suffix)


def test_literal_parser_has_no_history_or_approval_routing(steps):
    plan, review = parse_plan_call(f"create_plan(title='T', steps={steps!r})")
    assert review and plan.current_step_index == 0
    _, review = parse_plan_call(f"create_plan(title='T', steps={steps!r}, require_confirmation=False)")
    assert not review
    assert parse_plan_call("record()") is None
    with pytest.raises(ValueError):
        parse_plan_call("create_plan(title='T', steps=history[-1])")
    form = plan_form(plan)
    assert len(form.questions) == 2
    assert all(len(question.id) <= 64 for question in form.questions)
    assert form.questions[1].id.endswith(plan.plan_id)


def test_schema_preserves_names_and_no_public_plan_id_input():
    assert CreatePlanTool.name == 'create_plan'
    assert 'plan_id' not in CreatePlanTool.inputs
    assert set(PlanStatus) == {'pending','in_progress','completed','skipped'}
    assert UpdatePlanTool.emit_tool_event is False


def test_optional_dependencies_default_to_none(steps):
    create = CreatePlanTool()
    assert create.forward('Standalone', steps, require_confirmation=False)['step_count'] == 3
    with pytest.raises(RuntimeError, match='No active plan'):
        UpdatePlanTool().forward('step-0', 'completed')
