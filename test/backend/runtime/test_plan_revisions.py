# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared plan revision contract, preserving facts and existing HITL boundaries."""

import json
from copy import deepcopy
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from runtime.agentos.planning import PlanningRun, UpdatePlanInput

STEPS = [dict(id=name, title=name.upper(), description="Verify " + name) for name in ["a", "b"]]
REVISED = [*STEPS, dict(id="c", title="C", description="New delivery constraint")]


@pytest.fixture
def active():
    cache = {}
    redis = MagicMock()
    redis.setex.side_effect = lambda key, ttl, value: cache.__setitem__(key, value) or True
    redis.get.side_effect = lambda key: cache.get(key)
    events = []
    context = PlanningRun(scope=dict(tenant_id="t", user_id="u", conversation_id=1, run_id="r"), redis_client=redis)
    context.begin("owner", lambda kind, content: events.append((kind.value, content)))
    context.invoke("create_plan", title="Original", steps=STEPS, require_confirmation=False)
    context.invoke("update_plan", step_id="a", status="completed")
    yield context, redis, events
    context.close()


def test_major_revision_is_a_terminal_proposal_without_overwriting_execution(active):
    context, redis, events = active
    before = context.current_plan.model_dump()
    stored = deepcopy(redis.setex.call_args.args)
    writes = redis.setex.call_count
    result = context.invoke("update_plan", title="New scope", steps=REVISED)
    assert result["requires_confirmation"] is True
    assert context.current_plan.model_dump() == before
    assert redis.setex.call_count == writes and redis.setex.call_args.args == stored
    proposed = json.loads([body for kind, body in events if kind == "plan"][-1])
    assert proposed["plan_id"] != before["plan_id"]
    assert [step["status"] for step in proposed["steps"]] == ["completed", "pending", "pending"]
    assert events[-1][0] == "human_interaction" and context.terminal_answer
    with pytest.raises(RuntimeError, match="active planning"):
        context.invoke("update_plan", step_id="b", status="completed")


def test_minor_revision_keeps_identity_pointer_and_snapshot(active):
    context, redis, events = active
    plan_id = context.current_plan.plan_id
    context.invoke("update_plan", title="Refined", steps=REVISED, require_confirmation=False)
    assert context.current_plan.plan_id == plan_id
    assert context.current_step_index == 1
    assert [step.status for step in context.current_plan.steps] == ["completed", "in_progress", "pending"]
    assert json.loads(redis.setex.call_args.args[2])["plan"] == context.current_plan.model_dump()
    assert events[-1][0] == "plan"
    assert not context.terminal_answer
    count, writes = len(events), redis.setex.call_count
    context.invoke("update_plan", title="Refined", steps=REVISED, require_confirmation=False)
    assert len(events) == count and redis.setex.call_count == writes


@pytest.mark.parametrize(
    "steps",
    [STEPS[1:], [dict(STEPS[0], title="Different work"), STEPS[1]], [dict(STEPS[0], status="skipped"), STEPS[1]]],
)
def test_structure_cannot_remove_rewrite_or_supply_terminal_facts(active, steps):
    context, redis, events = active
    before, writes, count = context.current_plan.model_dump(), redis.setex.call_count, len(events)
    with pytest.raises(ValueError):
        context.invoke("update_plan", title="Invalid", steps=steps)
    assert context.current_plan.model_dump() == before
    assert redis.setex.call_count == writes and len(events) == count


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"step_id": "a"},
        {"status": "completed"},
        {"steps": STEPS},
        {"title": "X"},
        {"step_id": "a", "status": "completed", "title": "X", "steps": STEPS},
        {"title": "X", "steps": STEPS, "require_confirmation": "false"},
        {"step_id": "a", "status": "completed", "tenant_id": "foreign"},
    ],
)
def test_update_schema_rejects_incomplete_mixed_or_untrusted_arguments(arguments):
    with pytest.raises(ValidationError):
        UpdatePlanInput.model_validate(arguments)


def test_structural_update_requires_a_live_registered_plan():
    context = PlanningRun()
    context.begin("empty", lambda *_: pytest.fail("Unexpected output"))
    try:
        with pytest.raises(RuntimeError, match="No active plan"):
            context.invoke("update_plan", title="Missing", steps=STEPS)
    finally:
        context.close()


def test_confirmed_revision_on_new_run_preserves_completed_and_skipped_facts(active):
    context, _, events = active
    context.invoke("update_plan", step_id="b", status="skipped")
    context.invoke("update_plan", title="New scope", steps=REVISED)
    proposal = json.loads([body for kind, body in events if kind == "plan"][-1])
    confirmed = [{key: step[key] for key in ["id", "title", "description", "status"]} for step in proposal["steps"]]
    context.close()
    following = PlanningRun()
    following.begin("next", lambda *_: None)
    try:
        following.invoke("create_plan", title=proposal["title"], steps=confirmed, require_confirmation=False)
        assert following.current_step_index == 2
        assert [step.status for step in following.current_plan.steps] == ["completed", "skipped", "in_progress"]
        following.invoke("update_plan", step_id="c", status="completed")
        assert following.current_step_index == 3
    finally:
        following.close()


def test_structural_revision_can_consume_the_latest_current_run_snapshot(active):
    context, redis, _ = active
    context.current_plan = None
    context.invoke("update_plan", title="Recovered", steps=REVISED, require_confirmation=False)
    assert redis.get.call_count == 1
    assert context.current_step_index == 1 and context.current_plan.steps[0].status == "completed"


def test_reordering_unfinished_work_keeps_only_one_active_step(active):
    context, _, _ = active
    reordered = [STEPS[0], REVISED[2], STEPS[1]]
    context.invoke("update_plan", title="Reordered", steps=reordered, require_confirmation=False)
    assert context.current_step_index == 1
    assert [step.status for step in context.current_plan.steps] == ["completed", "in_progress", "pending"]


def test_structure_storage_failure_keeps_memory_facts_and_disables_stale_restore(active):
    context, redis, _ = active
    redis.setex.side_effect = RuntimeError("unavailable")
    context.invoke("update_plan", title="Revised", steps=REVISED, require_confirmation=False)
    assert context.current_plan.title == "Revised" and not context._plan_recoverable
    context.current_plan = None
    with pytest.raises(RuntimeError, match="No active plan"):
        context.invoke("update_plan", title="Old", steps=REVISED)


def test_stopped_owner_does_not_accept_structural_update(active):
    from threading import Event

    from nexent.core.concurrency.cancellation import RunTerminated

    context, redis, events = active
    context.stop_event = Event()
    context.stop_event.set()
    writes, count = redis.setex.call_count, len(events)
    with pytest.raises(RunTerminated):
        context.invoke("update_plan", title="Late", steps=REVISED)
    assert redis.setex.call_count == writes and len(events) == count


def test_structure_accepts_matching_status_assertions_but_inherits_backend_facts(active):
    context, _, events = active
    supplied = [
        dict(STEPS[0], status="completed"),
        dict(STEPS[1], status="in_progress"),
        dict(REVISED[2], status="pending"),
    ]
    context.invoke("update_plan", title="New scope", steps=supplied)
    candidate = json.loads([value for kind, value in events if kind == "plan"][-1])
    assert [step["status"] for step in candidate["steps"]] == ["completed", "pending", "pending"]


def test_structure_cannot_forge_progress_for_a_new_step(active):
    context, redis, events = active
    before, writes, count = context.current_plan.model_dump(), redis.setex.call_count, len(events)
    with pytest.raises(ValueError, match="recorded progress"):
        context.invoke("update_plan", title="Forged", steps=[*STEPS, dict(REVISED[2], status="completed")])
    assert context.current_plan.model_dump() == before
    assert redis.setex.call_count == writes and len(events) == count


@pytest.mark.parametrize("confirm", [True, False])
def test_create_cannot_replace_registered_facts_in_the_same_run(active, confirm):
    context, redis, events = active
    before, writes, count = context.current_plan.model_dump(), redis.setex.call_count, len(events)
    with pytest.raises(RuntimeError, match="already registered"):
        context.invoke("create_plan", title="Replacement", steps=STEPS, require_confirmation=confirm)
    assert context.current_plan.model_dump() == before
    assert redis.setex.call_count == writes and len(events) == count


def test_minor_structure_recalculates_unfinished_status_hints(active):
    context, _, _ = active
    context.invoke(
        "update_plan",
        title="Refined",
        steps=[dict(STEPS[0], status="completed"), dict(STEPS[1], status="pending"), REVISED[2]],
        require_confirmation=False,
    )
    assert [step.status for step in context.current_plan.steps] == ["completed", "in_progress", "pending"]


@pytest.mark.parametrize("arguments", [dict(step_id="a", status="completed"), dict(title="New", steps=STEPS)])
def test_unregistered_run_has_a_safe_actionable_registration_diagnostic(arguments):
    from nexent.core.agents.cores.jiuwen.errors import failure_error

    context = PlanningRun()
    events = []
    context.begin("owner", lambda *args: events.append(args))
    try:
        with pytest.raises(RuntimeError) as caught:
            context.invoke("update_plan", **arguments)
        diagnostic = failure_error(caught.value, request_id="probe", source="tool", name="update_plan")
        assert diagnostic.category == "planning_registration_required"
        assert "THIS run" in diagnostic.safe_message and "require_confirmation=False" in diagnostic.safe_message
        assert not events and context.current_plan is None
        context.invoke("create_plan", title="Confirmed", steps=STEPS, require_confirmation=False)
        context.invoke("update_plan", step_id="a", status="completed")
        assert context.current_plan.steps[0].status == "completed"
    finally:
        context.close()
