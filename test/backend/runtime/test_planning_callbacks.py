# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Preserve state callback, pointer and explicit-completion compatibility proofs."""
from unittest.mock import MagicMock
from nexent.core.agents.contracts.config import AgentPlan as _AgentPlan, PlanStep
from runtime.agentos.plan_state import PlanningState


def _PlanStep(**values):
    return PlanStep(**{"title": "", "description": "", **values})


def _make_core_agent(*, enable_planning=False):
    agent = PlanningState()
    agent._initialize_plan_state(enabled=enable_planning)
    if agent.plan_repo is not None:
        saved = []
        agent.plan_repo.saved = saved
        agent.plan_repo.save = lambda value, *args, **kwargs: saved.append(value)
    return agent


class TestOnPlanCreated:
    def test_stores_plan_and_resets_index(self):
        agent = _make_core_agent(enable_planning=True)
        plan = _AgentPlan(
            plan_id="p", title="t",
            steps=[_PlanStep(id="step-1"), _PlanStep(id="step-2")],
        )
        agent._on_plan_created(plan)
        assert agent.current_plan is plan
        assert agent.current_step_index == 0

    def test_works_without_repo(self):
        agent = _make_core_agent(enable_planning=False)
        plan = _AgentPlan(plan_id="p", title="t", steps=[_PlanStep(id="s")])
        agent._on_plan_created(plan)
        assert agent.current_plan is plan


class TestAdvanceCurrentIndex:
    def _make_plan(self, statuses):
        return _AgentPlan(
            plan_id="p", title="t",
            steps=[_PlanStep(id=f"step-{i+1}", status=s)
                   for i, s in enumerate(statuses)],
        )

    def test_no_plan_is_noop(self):
        agent = _make_core_agent(enable_planning=True)
        agent._advance_current_index()
        assert agent.current_step_index == 0

    def test_advances_past_completed_step(self):
        agent = _make_core_agent(enable_planning=True)
        plan = self._make_plan(["completed", "pending", "pending"])
        agent.current_plan = plan
        agent.current_step_index = 0
        agent._advance_current_index()
        assert agent.current_step_index == 1
        assert plan.steps[1].status == "in_progress"

    def test_advances_past_skipped_steps(self):
        agent = _make_core_agent(enable_planning=True)
        plan = self._make_plan(["skipped", "skipped", "pending"])
        agent.current_plan = plan
        agent.current_step_index = 0
        agent._advance_current_index()
        assert agent.current_step_index == 2
        assert plan.steps[2].status == "in_progress"

    def test_does_not_touch_already_in_progress(self):
        agent = _make_core_agent(enable_planning=True)
        plan = self._make_plan(["in_progress", "pending"])
        agent.current_plan = plan
        agent.current_step_index = 0
        agent._advance_current_index()
        assert agent.current_step_index == 0
        assert plan.steps[0].status == "in_progress"

    def test_past_end_of_plan(self):
        agent = _make_core_agent(enable_planning=True)
        plan = self._make_plan(["completed", "completed"])
        agent.current_plan = plan
        agent.current_step_index = 0
        agent._advance_current_index()
        assert agent.current_step_index == 2


class TestImplicitAdvanceStep:
    """Final text is not evidence of successful task execution."""

    def _make_plan(self, statuses):
        return _AgentPlan(
            plan_id="p", title="t",
            steps=[_PlanStep(id=f"step-{i+1}", status=s)
                   for i, s in enumerate(statuses)],
        )

    def test_does_not_complete_even_when_all_others_terminal(self):
        agent = _make_core_agent(enable_planning=True)
        plan = self._make_plan(["in_progress", "completed", "skipped"])
        agent.current_plan = plan
        agent.current_step_index = 0
        agent._implicit_advance_step()
        assert plan.steps[0].status == "in_progress"
        assert agent.current_step_index == 0
        assert agent.plan_repo.saved == []

    def test_no_op_when_later_steps_pending(self):
        agent = _make_core_agent(enable_planning=True)
        plan = self._make_plan(["in_progress", "pending", "pending"])
        agent.current_plan = plan
        agent.current_step_index = 0
        agent._implicit_advance_step()
        assert plan.steps[0].status == "in_progress"

    def test_no_op_when_current_not_in_progress(self):
        agent = _make_core_agent(enable_planning=True)
        plan = self._make_plan(["pending", "pending"])
        agent.current_plan = plan
        agent.current_step_index = 0
        agent._implicit_advance_step()
        assert plan.steps[0].status == "pending"

    def test_no_op_when_planning_disabled(self):
        agent = _make_core_agent(enable_planning=False)
        agent._implicit_advance_step()  # no crash
        assert agent.current_plan is None

    def test_no_op_when_index_past_end(self):
        agent = _make_core_agent(enable_planning=True)
        plan = self._make_plan(["completed"])
        agent.current_plan = plan
        agent.current_step_index = 5
        agent._implicit_advance_step()
        assert plan.steps[0].status == "completed"

    def test_implicit_hook_does_not_touch_repository(self, caplog):
        agent = _make_core_agent(enable_planning=True)
        plan = self._make_plan(["in_progress", "completed", "completed"])
        agent.current_plan = plan
        agent.current_step_index = 0
        agent.plan_repo.save = MagicMock(side_effect=RuntimeError("redis down"))
        agent._implicit_advance_step()  # no crash
        assert plan.steps[0].status == "in_progress"
        agent.plan_repo.save.assert_not_called()


class TestOnStepUpdatedCallback:
    def test_callback_installs_precomputed_transition(self):
        """_on_step_updated only advances the pointer; step status must already be
        updated by UpdatePlanTool.forward before this callback fires."""
        agent = _make_core_agent(enable_planning=True)
        plan = _AgentPlan(
            plan_id="p", title="t",
            steps=[
                _PlanStep(id="step-1", status="completed"),  # already flipped by tool
                _PlanStep(id="step-2", status="pending"),
            ],
        )
        agent.current_plan = plan
        agent.current_step_index = 0
        agent._advance_current_index()
        agent._on_step_updated(plan, "step-1", "completed")
        assert agent.current_plan is plan
        assert agent.current_step_index == 1
        assert plan.steps[1].status == "in_progress"


class TestCleanupPlan:
    def test_cleanup_invalidates_owner_without_completing_or_writing(self):
        agent = _make_core_agent(enable_planning=True)
        plan = _AgentPlan(
            plan_id="p", title="t",
            steps=[
                _PlanStep(id="step-1", status="completed"),
                _PlanStep(id="step-2", status="in_progress"),
            ],
        )
        agent.current_plan = plan
        agent._cleanup_plan()
        assert agent.plan_repo.saved == []
        assert agent._plan_recoverable is False
        assert plan.steps[1].status == "in_progress"

    def test_noop_when_planning_disabled(self):
        agent = _make_core_agent(enable_planning=False)
        agent._cleanup_plan()

    def test_noop_when_no_plan(self):
        agent = _make_core_agent(enable_planning=True)
        agent._cleanup_plan()
        assert agent.plan_repo.saved == []

    def test_save_failure_is_swallowed(self, caplog):
        agent = _make_core_agent(enable_planning=True)
        plan = _AgentPlan(plan_id="p", title="t", steps=[_PlanStep(id="step-1")])
        agent.current_plan = plan
        agent.plan_repo.save = MagicMock(side_effect=RuntimeError("boom"))
        agent._cleanup_plan()  # no crash
