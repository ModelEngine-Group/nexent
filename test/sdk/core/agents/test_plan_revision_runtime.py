# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Actual smolagents loop dispatches shared structural updates and terminal receipts."""

import json
from types import SimpleNamespace

import pytest
from test_clarification_runtime import build_agent as build_agent
from test_clarification_runtime import events

from nexent.core.agents.resources.tools import ToolResources
from runtime.agentos.planning import PlanningRun


@pytest.mark.parametrize("major", [True, False])
def test_structural_update_uses_shared_backend_and_ends_major_turn(build_agent, major):
    context = PlanningRun()
    tools = [ToolResources.create_langchain_tool(SimpleNamespace(), config) for config in context.tool_configs()]
    steps = [
        {"id": "a", "title": "Input", "description": "Verify input"},
        {"id": "b", "title": "Report", "description": "Verify report"},
    ]
    revised = [*steps, {"id": "c", "title": "Extra", "description": "New constraint"}]
    outputs = [
        f"<code>create_plan(title='Run', steps={steps!r}, require_confirmation=False)</code>",
        "<code>update_plan(step_id='a', status='completed')</code>",
        f"<code>update_plan(title='Revised', steps={revised!r}, require_confirmation={major!r})</code>",
    ]
    if not major:
        outputs.append("<final_answer>Done</final_answer>")
    agent, model, observer = build_agent(outputs, tools, enable_planning=True, local_tool_context=context)
    result = str(agent.run("Execute the confirmed plan and account for new constraints"))
    rows = events(observer)
    plans = [json.loads(row["content"]) for row in rows if row["type"] == "plan"]
    assert context._plan_closed and context.current_plan.steps[0].status == "completed"
    assert plans[-1]["steps"][0]["status"] == "completed"
    if major:
        assert len(model.calls) == 3 and "Revised" in result
        assert context.current_plan.title == "Run"
        assert sum(row["type"] == "human_interaction" for row in rows) == 1
        assert plans[-1]["plan_id"] != plans[0]["plan_id"]
    else:
        assert len(model.calls) == 4 and result == "Done"
        assert context.current_plan.title == "Revised"
        assert not any(row["type"] == "human_interaction" for row in rows)


def test_mixed_structural_update_is_repaired_before_business_code(build_agent):
    context = PlanningRun()
    tools = [ToolResources.create_langchain_tool(SimpleNamespace(), config) for config in context.tool_configs()]
    outputs = [
        "<code>raise RuntimeError('business ran'); update_plan(title='Bad', steps=[])</code>",
        "<final_answer>Rejected mixed proposal.</final_answer>",
    ]
    agent, model, observer = build_agent(outputs, tools, enable_planning=True, local_tool_context=context)
    assert str(agent.run("Review only")) == "Rejected mixed proposal."
    assert len(model.calls) == 2
    assert context.current_plan is None
    assert not any(
        "business ran" in str(event.get("content")) for event in events(observer) if event["type"] == "error"
    )


@pytest.mark.parametrize("history_enabled", [False, True])
def test_planning_results_are_observations_in_the_next_model_request(build_agent, monkeypatch, history_enabled):
    if history_enabled:
        import test_clarification_runtime as fixtures

        from nexent.core.agents.context.execution_history import ExecutionHistory
        from nexent.core.utils.observer import MessageObserver

        def observer_with_history():
            observer = MessageObserver()
            observer.execution_history = ExecutionHistory()
            return observer

        monkeypatch.setattr(fixtures, "MessageObserver", observer_with_history)
    context = PlanningRun()
    tools = [ToolResources.create_langchain_tool(SimpleNamespace(), config) for config in context.tool_configs()]
    steps = [{"id": "a", "title": "A", "description": "Verify a"}]
    agent, model, observer = build_agent(
        [
            f"<code>create_plan(title='Run', steps={steps!r}, require_confirmation=False)</code>",
            f"<code>update_plan(title='Refined', steps={steps!r}, require_confirmation=False)</code>",
            "<final_answer>Done</final_answer>",
        ],
        tools,
        enable_planning=True,
        local_tool_context=context,
    )
    agent.run("Execute the confirmed plan")
    assert "step_count" in str(model.calls[1]), "Registration result was omitted from model memory"
    assert "requires_confirmation" in str(model.calls[2]), "Structural update result was omitted from model memory"
    if history_enabled:
        records = [json.loads(row["content"]) for row in events(observer) if row["type"] == "execution_result"]
        assert len(records) == 2, "Local planning calls were omitted from canonical execution records"
        first = observer.execution_history.get(records[0]["execution_key"])
        assert "step_count" in first.fields["RETURN_VALUE"]
        assert first.model_action["dispatch_state"] == "dispatched"


def test_progress_supports_normal_positional_python_calls(build_agent):
    context = PlanningRun()
    tools = [ToolResources.create_langchain_tool(SimpleNamespace(), config) for config in context.tool_configs()]
    steps = [{"id": "a", "title": "A", "description": "Verify a"}]
    agent, _, _ = build_agent(
        [
            f"<code>create_plan(title='Run', steps={steps!r}, require_confirmation=False)</code>",
            "<code>update_plan('a', 'completed')</code>",
            "<final_answer>Done</final_answer>",
        ],
        tools,
        enable_planning=True,
        local_tool_context=context,
    )
    agent.run("Execute the confirmed plan")
    assert context.current_step_index == 1 and context.current_plan.steps[0].status == "completed"


def test_trusted_host_bridge_maps_positions_and_rejects_ambiguous_binding():
    context = PlanningRun()
    tools = [ToolResources.create_langchain_tool(SimpleNamespace(), config) for config in context.tool_configs()]
    context.begin("binding", lambda *_: None)
    try:
        tools[0].forward("Run", [{"id": "a", "title": "A", "description": "Verify a"}], False)
        with pytest.raises(TypeError, match="Multiple values"):
            tools[1].forward("a", step_id="a", status="completed")
        with pytest.raises(TypeError, match="Too many"):
            tools[1].forward(*range(6))
        tools[1].forward("a", "completed")
        assert context.current_step_index == 1
    finally:
        context.close()


def test_domain_errors_reach_the_model_as_actionable_feedback(build_agent):
    context = PlanningRun()
    tools = [ToolResources.create_langchain_tool(SimpleNamespace(), config) for config in context.tool_configs()]
    steps = [
        {"id": "a", "title": "A", "description": "Verify a"},
        {"id": "b", "title": "B", "description": "Verify b"},
    ]
    invalid = [dict(steps[0], status="skipped"), steps[1]]
    agent, model, _ = build_agent(
        [
            f"<code>create_plan(title='Run', steps={steps!r}, require_confirmation=False)</code>",
            "<code>update_plan('a', 'completed')</code>",
            f"<code>update_plan(title='Bad', steps={invalid!r})</code>",
            f"<code>update_plan(title='Corrected', steps={steps!r})</code>",
        ],
        tools,
        enable_planning=True,
        local_tool_context=context,
    )
    agent.run("Execute the confirmed plan, then account for new scope")
    assert "recorded progress" in str(model.calls[3])
    assert context.terminal_answer and context.current_plan.steps[0].status == "completed"
