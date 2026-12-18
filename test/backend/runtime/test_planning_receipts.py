# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Backend local MCP plans retain trusted receipts and live-owner isolation."""
import json
from copy import deepcopy
from threading import Event
from unittest.mock import MagicMock

import pytest

from infrastructure.planning_tool_context import PLAN_RECEIPT_KEY, bind_planning_context
from runtime.agentos.planning import PlanningRun
from tool_collection.mcp.plan_tools import create_plan

STEPS = [{"id": "a", "title": "Input", "description": "Verify input"},
         {"id": "b", "title": "Report", "description": "Verify report"}]


@pytest.fixture
def run():
    redis = MagicMock()
    redis.setex.return_value = True
    context = PlanningRun(scope=dict(tenant_id="t", user_id="u", conversation_id=3, run_id="r"),
                          redis_client=redis, stop_event=Event())
    events = []
    context.begin("inv", lambda kind, content: events.append((kind.value, content)))
    yield context, redis, events
    context.close()


def test_mcp_requires_host_context_and_model_schema_has_no_identity_fields():
    with pytest.raises(RuntimeError, match="trusted active"):
        create_plan("Review", STEPS)
    tools = PlanningRun().tool_configs()
    assert [tool.source for tool in tools] == ["langchain", "langchain"]
    assert set(tools[0].metadata.args_schema.model_fields) == {"title", "steps", "require_confirmation"}
    assert set(tools[1].metadata.args_schema["properties"]) == {"step_id", "status", "title", "steps", "require_confirmation"}
    with pytest.raises(RuntimeError, match="active planning"):
        tools[0].metadata.invoke({"title": "Review", "steps": STEPS})


@pytest.mark.asyncio
async def test_mcp_registration_uses_the_same_backend_operations():
    from tool_collection.mcp.plan_mcp_service import plan_mcp_service
    registered = await plan_mcp_service.get_tools()
    assert set(registered) == {"create_plan", "update_plan"}
    assert all(tool.meta == {"nexent_internal": True} for tool in registered.values())
    assert registered["create_plan"].parameters["properties"]["require_confirmation"]["default"] is True


def test_proposal_is_pending_receipt_terminal_without_checkpoint(run):
    context, redis, events = run
    result = context.invoke("create_plan", title="Review", steps=STEPS)
    assert result["requires_confirmation"]
    assert [kind for kind, _ in events] == ["plan", "human_interaction"]
    assert all(step["status"] == "pending" for step in json.loads(events[0][1])["steps"])
    assert context.current_plan is None and "Verify input" in context.terminal_answer
    redis.setex.assert_not_called()
    with pytest.raises(RuntimeError, match="active planning"):
        context.invoke("create_plan", title="Late", steps=STEPS, require_confirmation=False)


def test_execution_updates_save_before_receipts_and_consume_exact_snapshot(run):
    context, redis, events = run
    context.invoke("create_plan", title="Run", steps=STEPS, require_confirmation=False)
    context.invoke("update_plan", step_id="a", status="completed")
    assert context.current_step_index == 1
    assert [json.loads(value) for kind, value in events if kind == "plan_step_update"] == [
        {"step_id": "a", "status": "completed"}, {"step_id": "b", "status": "in_progress"}]
    assert json.loads(redis.setex.call_args.args[2])["plan"]["current_step_index"] == 1
    redis.get.return_value = redis.setex.call_args.args[2]
    context.current_plan = None
    context.invoke("update_plan", step_id="b", status="completed")
    assert context.current_step_index == 2
    writes = redis.setex.call_count
    count = len(events)
    context.invoke("update_plan", step_id="b", status="completed")
    assert redis.setex.call_count == writes and len(events) == count


def test_receipt_forgery_wrong_owner_duplicate_and_close(run):
    context, _, events = run
    with bind_planning_context(context):
        output = create_plan("Run", STEPS, False)
    bad = deepcopy(output.meta)
    bad[PLAN_RECEIPT_KEY]["events"][0]["content"] = "forged"
    with pytest.raises(ValueError, match="match"):
        context.consume_receipt("create_plan", bad)
    other = PlanningRun()
    other.begin("other", lambda *_: pytest.fail("Foreign receipt emitted"))
    try:
        with pytest.raises(ValueError, match="match"):
            other.consume_receipt("create_plan", output.meta)
    finally:
        other.close()
    assert not events
    assert context.consume_receipt("create_plan", output.meta)
    assert context.consume_receipt("create_plan", output.meta) is False
    assert len(events) == 1
    context.close()
    with pytest.raises(RuntimeError, match="active planning"):
        context.consume_receipt("create_plan", output.meta)


def test_event_failure_invalidates_recovery_and_retires_run(run):
    context, _, _ = run
    context._sink = MagicMock(side_effect=RuntimeError("stream closed"))
    with pytest.raises(RuntimeError, match="stream closed"):
        context.invoke("create_plan", title="Run", steps=STEPS, require_confirmation=False)
    assert not context._plan_recoverable and context._checkpoint_plan_id is None
    with pytest.raises(RuntimeError, match="active planning"):
        context.invoke("update_plan", step_id="a", status="completed")


@pytest.mark.asyncio
async def test_registered_mcp_tool_preserves_metadata_and_exact_operation(run):
    from tool_collection.mcp.plan_mcp_service import plan_mcp_service
    context, _, events = run
    registered = await plan_mcp_service.get_tools()
    with bind_planning_context(context):
        result = await registered["create_plan"].run({"title": "Run", "steps": STEPS, "require_confirmation": False})
    assert not events
    assert context.consume_receipt("create_plan", result.meta)
    assert len(events) == 1 and events[0][0] == "plan"
    with bind_planning_context(context):
        update = await registered["update_plan"].run({"step_id": "a", "status": "completed"})
    context.consume_receipt("update_plan", update.meta)
    assert context.current_step_index == 1 and len(events) == 3


@pytest.mark.parametrize("field,value", [("scope", {}), ("tool_name", "update_plan"), ("event_id", "unknown")])
def test_receipt_identity_tampering_is_rejected_without_output(run, field, value):
    context, _, events = run
    with bind_planning_context(context):
        output = create_plan("Run", STEPS, False)
    meta = deepcopy(output.meta)
    meta[PLAN_RECEIPT_KEY][field] = value
    with pytest.raises(ValueError, match="match"):
        context.consume_receipt("create_plan", meta)
    assert not events


def test_concurrent_updates_keep_a_complete_snapshot_and_one_pointer(run):
    from concurrent.futures import ThreadPoolExecutor
    context, redis, events = run
    context.invoke("create_plan", title="Run", steps=STEPS, require_confirmation=False)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(context.invoke, "update_plan", step_id=step, status="completed") for step in ["a", "b"]]
        for future in futures:
            future.result(timeout=5)
    assert context.current_step_index == 2
    assert all(step.status == "completed" for step in context.current_plan.steps)
    stored = json.loads(redis.setex.call_args.args[2])["plan"]
    assert stored["current_step_index"] == 2 and all(step["status"] == "completed" for step in stored["steps"])
    assert {json.loads(value)["step_id"] for kind, value in events
            if kind == "plan_step_update" and json.loads(value)["status"] == "completed"} == {"a", "b"}


def test_receipt_scope_does_not_alias_the_trusted_owner(run):
    context, _, _ = run
    with bind_planning_context(context):
        output = create_plan("Run", STEPS, False)
    output.meta[PLAN_RECEIPT_KEY]["scope"]["tenant_id"] = "foreign"
    assert context._receipt_scope["tenant_id"] == "t"
    with pytest.raises(ValueError, match="match"):
        context.consume_receipt("create_plan", output.meta)


def test_pending_review_receipt_blocks_registration_before_delivery(run):
    context, redis, events = run
    with bind_planning_context(context):
        output = create_plan("Review", STEPS)
        with pytest.raises(RuntimeError, match="receipt"):
            create_plan("Unreviewed execution", STEPS, False)
    assert context.current_plan is None and not events
    redis.setex.assert_not_called()
    assert context.consume_receipt("create_plan", output.meta)
    assert context.terminal_answer


def test_pending_revision_receipt_blocks_further_plan_mutation(run):
    from tool_collection.mcp.plan_tools import update_plan
    context, redis, events = run
    context.invoke("create_plan", title="Run", steps=STEPS, require_confirmation=False)
    before = context.current_plan.model_dump()
    writes, count = redis.setex.call_count, len(events)
    with bind_planning_context(context):
        output = update_plan(title="New scope", steps=STEPS)
        with pytest.raises(RuntimeError, match="receipt"):
            update_plan(step_id="a", status="completed")
    assert context.current_plan.model_dump() == before
    assert redis.setex.call_count == writes and len(events) == count
    assert context.consume_receipt("update_plan", output.meta)
    assert context.terminal_answer


def test_duplicate_receipt_still_requires_matching_scope_and_operation(run):
    context, _, _ = run
    with bind_planning_context(context):
        output = create_plan("Run", STEPS, False)
    assert context.consume_receipt("create_plan", output.meta)
    forged = deepcopy(output.meta)
    forged[PLAN_RECEIPT_KEY]["scope"]["tenant_id"] = "foreign"
    with pytest.raises(ValueError, match="match"):
        context.consume_receipt("create_plan", forged)
    with pytest.raises(ValueError, match="match"):
        context.consume_receipt("update_plan", output.meta)
    assert context.consume_receipt("create_plan", output.meta) is False


@pytest.mark.parametrize("arguments", [{"step_id": "a", "status": "completed"},
                                     {"title": "Revision", "steps": STEPS}])
def test_failed_snapshot_requires_a_new_run_not_reregistration(run, arguments):
    context, redis, events = run
    context.invoke("create_plan", title="Run", steps=STEPS, require_confirmation=False)
    writes, count = redis.setex.call_count, len(events)
    context.current_plan = None
    redis.get.return_value = None
    with pytest.raises(RuntimeError, match="new run"):
        context.invoke("update_plan", **arguments)
    assert not context._plan_recoverable
    assert redis.setex.call_count == writes and len(events) == count
    with pytest.raises(RuntimeError):
        context.invoke("create_plan", title="Replacement", steps=STEPS, require_confirmation=False)


def test_model_arguments_cannot_override_the_bound_operation(run):
    context, redis, events = run
    update = context.tool_configs()[1].metadata
    with pytest.raises((TypeError, ValueError)):
        update.invoke({"_name": "create_plan", "title": "Injected registration", "steps": STEPS,
                       "require_confirmation": False})
    assert context.current_plan is None and not events
    redis.setex.assert_not_called()
