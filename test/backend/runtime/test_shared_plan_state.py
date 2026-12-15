# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared run-owned plan checkpoints preserve exact state and reject stale owners."""

from unittest.mock import MagicMock

import pytest

from nexent.core.agents.contracts.planning import build_plan
from runtime.agentos.plan_state import PlanningState


@pytest.fixture
def owner():
    state = PlanningState()
    redis = MagicMock()
    redis.setex.return_value = True
    state._initialize_plan_state(redis, enabled=True)
    state._begin_plan_run(dict(tenant_id="t", user_id="u", conversation_id=3, run_id="r"), "inv")
    return state, redis


def test_checkpoint_restores_only_latest_live_owner(owner):
    state, redis = owner
    plan = build_plan("Check", [{"id": "a", "title": "Input", "description": "Verify input"}])
    plan.steps[0].status = "in_progress"
    state._on_plan_created(plan)
    state._save_plan_checkpoint()
    redis.get.return_value = redis.setex.call_args.args[2]
    state.current_plan = None
    assert state._restore_plan_checkpoint().model_dump() == plan.model_dump()
    assert state.current_step_index == 0
    state._cleanup_plan()
    state.current_plan = None
    redis.get.reset_mock()
    assert state._restore_plan_checkpoint() is None
    redis.get.assert_not_called()


def test_failed_checkpoint_disables_recovery_without_discarding_work(owner):
    state, redis = owner
    plan = build_plan("Check", [{"id": "a", "title": "Input", "description": "Verify input"}])
    state._on_plan_created(plan)
    redis.setex.side_effect = OSError("offline")
    state._save_plan_checkpoint()
    assert state.current_plan is plan
    assert not state._plan_recoverable
    assert state._restore_plan_checkpoint() is None


def test_new_run_cannot_inherit_previous_plan_or_checkpoint(owner):
    state, redis = owner
    state._checkpoint_plan_id = "old"
    state._plan_recoverable = True
    state._begin_plan_run(None, "new")
    assert state.current_plan is None and state.current_step_index == 0
    assert state._plan_scope is None and not state._plan_recoverable
    assert state._checkpoint_plan_id is None
