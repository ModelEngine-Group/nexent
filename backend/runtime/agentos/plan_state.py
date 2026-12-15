# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run-owned planning state shared by execution adapters; no model decision parsing."""

import threading

from infrastructure.redis.plan_repo import PlanRepo
from nexent.core.agents.contracts.config import AgentPlan


class PlanningState:
    """Maintain one plan pointer and a bounded live-owner checkpoint anchor."""

    def _initialize_plan_state(self, redis_client=None, *, enabled=False):
        self.plan_repo = PlanRepo(redis_client=redis_client) if enabled else None
        self.current_plan = None
        self._plan_closed = False
        self._plan_lock = threading.RLock()
        self._plan_scope = None
        self._plan_revision = 0
        self._plan_recoverable = False
        self._checkpoint_plan_id = None

    def _begin_plan_run(self, scope, invocation_id):
        self._plan_closed = False
        self.current_plan = None
        self._plan_revision = 0
        self._plan_recoverable = False
        self._checkpoint_plan_id = None
        self._plan_scope = {**scope, "invocation_id": invocation_id} if scope else None

    @property
    def current_step_index(self):
        """Keep the legacy accessor backed by the plan model's sole pointer."""
        plan = getattr(self, "current_plan", None)
        return plan.current_step_index if plan is not None else 0

    @current_step_index.setter
    def current_step_index(self, value):
        plan = getattr(self, "current_plan", None)
        if plan is not None:
            plan.current_step_index = value

    def _on_plan_created(self, plan: "AgentPlan") -> None:
        """Register the model-selected execution checklist without interpreting replies."""
        if getattr(self, "_plan_closed", False):
            raise RuntimeError("Cannot register a plan after its run has ended")
        self.current_plan = plan
        self._plan_revision = 0
        self._checkpoint_plan_id = plan.plan_id
        self._plan_recoverable = False

    def _on_step_updated(self, plan: "AgentPlan", step_id: str, status: str) -> None:
        """Install the complete already-validated transition before persistence/events."""
        self.current_plan = plan

    def _advance_current_index(self) -> None:
        from nexent.core.agents.contracts.planning import advance_plan

        if self.current_plan:
            advance_plan(self.current_plan)

    def _implicit_advance_step(self) -> None:
        """Completion is explicit; a final answer is not evidence a step succeeded."""

    def _save_plan_checkpoint(self):
        self._plan_recoverable = False
        scope = getattr(self, "_plan_scope", None)
        if self.plan_repo is None or not scope or self.current_plan is None:
            return
        revision = self._plan_revision + 1
        if self.plan_repo.save_checkpoint(scope, revision, self.current_plan.model_dump()):
            self._plan_revision = revision
            self._checkpoint_plan_id = self.current_plan.plan_id
            self._plan_recoverable = True

    def _restore_plan_checkpoint(self):
        from nexent.core.agents.contracts.config import AgentPlan

        if not (getattr(self, "_plan_recoverable", False) and self._plan_scope and self.plan_repo):
            return None
        raw = self.plan_repo.load_checkpoint(self._plan_scope, self._plan_revision, self._checkpoint_plan_id)
        try:
            if not raw or set(raw) != {"plan_id", "title", "steps", "current_step_index"}:
                raise ValueError("Invalid checkpoint")
            plan = AgentPlan.model_validate(raw, strict=True)
            from nexent.core.agents.contracts.planning import build_plan

            build_plan(
                plan.title,
                [{"id": step.id, "title": step.title, "description": step.description} for step in plan.steps],
            )
            expected = next(
                (i for i, step in enumerate(plan.steps) if step.status not in {"completed", "skipped"}),
                len(plan.steps),
            )
            if (
                plan.current_step_index != expected
                or any(step.status == "in_progress" and i != expected for i, step in enumerate(plan.steps))
                or (expected < len(plan.steps) and plan.steps[expected].status != "in_progress")
            ):
                raise ValueError("Invalid checkpoint pointer")
        except (ValueError, TypeError):
            self._plan_recoverable = False
            return None
        self.current_plan = plan
        return plan

    def _cleanup_plan(self) -> None:
        """Serialize terminal cleanup with tool transitions and retire the owner."""
        lock = getattr(self, "_plan_lock", None) or threading.RLock()
        with lock:
            self._plan_closed = True
            self._plan_recoverable = False
            self._checkpoint_plan_id = None
            self._plan_scope = None
