# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise model termination and shared checklist updates at the Jiuwen adapter seam."""

import json
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from runtime.agentos.planning import PlanningRun
from nexent.core.agents.contracts.config import AgentConfig
from tools.mcp.nl2agent.plan_policy import build_plan, plan_form
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
from nexent.core.agents.cores.jiuwen.clarification import ClarificationRequested, JiuwenClarification
from nexent.core.agents.cores.jiuwen.model import JiuwenServiceModel
from nexent.core.agents.orchestration.children import child_run_info
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel
from nexent.core.concurrency import RunCancellationScope
from nexent.core.model_service.contracts import ToolCall
from nexent.core.utils.observer import MessageObserver
from test_jiuwen_clarification import loop_manager
from test_jiuwen_model_service import message, saved_profile


STEPS = [{"id": "a", "title": "Input", "description": "Verify input"},
         {"id": "b", "title": "Report", "description": "Verify report"}]


def test_parallel_children_leave_the_started_parent_plan_owned_by_root(mocker):
    context = PlanningRun()
    emit = mocker.Mock()
    context.begin("root", emit)
    parent = AgentRunInfo(
        query="Delegate three tasks", observer=MessageObserver(), model_config_list=[], stop_event=Event(),
        agent_config=AgentConfig(name="root", description="Root", model_name="fixture", tools=[], enable_planning=True),
        local_tool_context=context, sandbox_config=SandboxConfig(level=SandboxLevel.DOCKER),
    )
    child_config = AgentConfig(name="child", description="Child", model_name="fixture", tools=[])
    execution_loop = mocker.Mock()
    execution_loop.run.side_effect = ["A", "B", "C"]
    mocker.patch("nexent.core.agents.cores.jiuwen.execution_loop.get_execution_loop", return_value=execution_loop)
    try:
        context.invoke("create_plan", title="Root plan", steps=STEPS, require_confirmation=False)
        original_plan = context.current_plan
        children = []
        for expected in ("A", "B", "C"):
            info = child_run_info(parent, child_config, RunCancellationScope(), parallel_mode="sandbox")
            adapter = JiuwenAdapter(info)
            adapter.scope = info.cancellation_scope
            adapter.manager = mocker.Mock()
            adapter.events.final_answer = expected
            mocker.patch.object(adapter, "_connect_mcp")
            children.append(adapter.run())

        assert children == ["A", "B", "C"]
        assert parent.local_tool_context is context and context.current_plan is original_plan
        with pytest.raises(RuntimeError, match="Planning run cannot be rebound or restarted"):
            context.begin("different owner", mocker.Mock())
        context.invoke("update_plan", step_id="a", status="completed")
        assert context.current_plan.steps[0].status == "completed"
    finally:
        context.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [False, True])
async def test_model_ends_proposal_before_native_or_text_tool_dispatch(saved_profile, text):
    profile = saved_profile.model_dump()
    if text:
        profile["capabilities"]["tools"]["status"] = "unsupported"
    profile = type(saved_profile).model_validate(profile)
    control = JiuwenClarification(set(), host_actions=PlanningRun())
    arguments = {"title": "Review", "steps": STEPS}
    response = message(f"<code>create_plan(title='Review', steps={STEPS!r})</code>") if text else message(
        "", tool_calls=[ToolCall(name="create_plan", provider_call_id="plan-1", index=0,
                                 raw_arguments=json.dumps(arguments), parsed_arguments=arguments)])
    response = response.model_copy(update={"finish_reason": "stop" if text else "tool_calls"})
    service = SimpleNamespace(ainvoke=AsyncMock(return_value=response))
    model = JiuwenServiceModel(service, profile, RunCancellationScope(), clarification=control)
    tools = [{"name": "create_plan", "description": "Propose", "parameters": {
        "type": "object", "properties": {"title": {"type": "string"}, "steps": {"type": "array"}},
        "required": ["title", "steps"]}}]
    result = await model.invoke("Propose a plan only", tools=tools)
    assert result is not None and not hasattr(control, "plan")
    assert service.ainvoke.await_count == 1



def test_adapter_publishes_pending_proposal_and_readable_fallback_without_checkpoint(loop_manager):
    observer = MessageObserver()
    context = PlanningRun()
    info = SimpleNamespace(agent_config=AgentConfig(name="root", description="Root", model_name="fixture",
        tools=[], enable_planning=True), observer=observer, local_tool_context=context)
    adapter = JiuwenAdapter(info)
    adapter.manager, adapter.scope = loop_manager, RunCancellationScope(Event())
    async def propose():
        context.invoke("create_plan", title="Review", steps=STEPS)
        return None
    adapter._run_async = propose
    result = adapter.run()
    events = [json.loads(value) for value in observer.message_query]
    assert [event["type"] for event in events] == ["plan", "human_interaction", "final_answer"]
    assert all(event["agent_core"] == "jiuwen" for event in events)
    assert [event["sequence"] for event in events] == [1, 2, 3]
    assert "Verify input" in result and adapter.current_plan is None
    assert context._checkpoint_plan_id is None and context._plan_scope is None
    assert adapter.events.finish().status == "completed"


@pytest.mark.parametrize("stopped", [False, True])
def test_failed_or_stopped_execution_preserves_steps_and_clears_live_anchor(loop_manager, stopped):
    import asyncio
    from nexent.core.concurrency.cancellation import RunTerminated

    context = PlanningRun()
    info = SimpleNamespace(agent_config=AgentConfig(name="root", description="Root", model_name="fixture",
        tools=[], enable_planning=True), observer=MessageObserver(), local_tool_context=context)
    adapter = JiuwenAdapter(info)
    adapter.manager, adapter.scope = loop_manager, RunCancellationScope(Event())
    async def failed_run():
        context.invoke("create_plan", title="Run", steps=STEPS, require_confirmation=False)
        if stopped:
            raise asyncio.CancelledError()
        raise RuntimeError("dependency failed")
    adapter._run_async = failed_run
    with pytest.raises(RunTerminated if stopped else RuntimeError):
        adapter.run()
    assert [step.status for step in adapter.current_plan.steps] == ["in_progress", "pending"]
    assert context._checkpoint_plan_id is None and not context._plan_recoverable


@pytest.mark.parametrize("proposal", [True, False, "major", "minor", "recover"])
@pytest.mark.parametrize("text", [False, True])
def test_native_harness_executes_the_registered_plan_tools(saved_profile, tmp_path, proposal, text):
    import asyncio
    from nexent.core.agents.contracts.config import ModelConfig, ToolConfig
    from nexent.core.agents.contracts.run import AgentRunInfo
    from nexent.core.concurrency import LanePolicy, ThreadManager
    from nexent.core.agents.orchestration.execution import shutdown_default_agent_thread_manager
    from test_jiuwen_model_service import completion, stream_service

    if text:
        data = saved_profile.model_dump()
        data["capabilities"]["tools"]["status"] = "unsupported"
        saved_profile = type(saved_profile).model_validate(data)

    def action(name, arguments):
        if text:
            code = name + "(" + ", ".join(key + "=" + repr(value) for key, value in arguments.items()) + ")"
            return message("<code>" + code + "</code>")
        return message("", tool_calls=[ToolCall(name=name, provider_call_id="call-" + uuid4().hex,
            index=0, raw_arguments=json.dumps(arguments), parsed_arguments=arguments)]).model_copy(
                update={"finish_reason": "tool_calls"})

    responses = [action("create_plan", {"title": "Native harness", "steps": STEPS,
                                        "require_confirmation": proposal is True})]
    recover = proposal == "recover"
    if recover:
        responses.insert(0, action("update_plan", {"step_id": "a", "status": "completed"}))
    revision = isinstance(proposal, str) and not recover
    if revision:
        responses.extend([action("update_plan", {"step_id": "a", "status": "completed"}),
            action("update_plan", {"title": "Revised scope", "steps": [*STEPS,
                {"id":"c", "title":"Extra", "description":"New constraint"}],
                "require_confirmation": proposal == "major"})])
        if proposal == "minor":
            responses.append(message("Done"))
    if proposal is False or recover:
        responses.extend([action("update_plan", {"step_id": "a", "status": "completed"}),
                          action("update_plan", {"step_id": "b", "status": "completed"}), message("Done")])
    pending = iter(responses)
    service, closed = stream_service(lambda request: [completion(request, next(pending))])
    service.ainvoke = AsyncMock(side_effect=lambda *args, **kwargs: next(pending))
    manager = ThreadManager("native-planning-ut", {name: LanePolicy(name=name, max_workers=2, max_queue_size=4)
        for name in ["background-service", "agent-run", "model-tool-io", "sandbox"]})
    manager.start()
    observer = MessageObserver()
    context = PlanningRun()
    info = AgentRunInfo(query="Review the plan" if proposal else "Execute the plan I confirm now", tenant_id="tenant",
        user_id="user", stop_event=Event(), observer=observer, thread_manager=manager, model_service=service,
        local_tool_context=context,
        workspace_path=str(tmp_path), agent_config=AgentConfig(name="root", description="Root", model_name="fixture",
            tools=context.tool_configs(),
            enable_planning=True, max_steps=8), model_config_list=[ModelConfig(cite_name="fixture",
            model_name=saved_profile.identity.request_model_id, url=saved_profile.connection.base_url,
            resolved_profile=saved_profile)])
    adapter = JiuwenAdapter(info)
    try:
        adapter.validate()
        adapter.prepare()
        result = adapter.run()
        rows = [json.loads(value) for value in observer.message_query]
        if revision:
            assert adapter.current_plan.steps[0].status == "completed"
            plans = [json.loads(row["content"]) for row in rows if row["type"] == "plan"]
            if proposal == "major":
                assert "Revised scope" in result
                assert sum(row["type"] == "human_interaction" for row in rows) == 1
                assert adapter.current_plan.title == "Native harness"
                assert plans[-1]["steps"][0]["status"] == "completed"
                assert plans[-1]["steps"][1]["status"] == "pending"
                assert plans[-1]["plan_id"] != plans[0]["plan_id"]
            else:
                assert result == "Done" and adapter.current_plan.title == "Revised scope"
                assert len(adapter.current_plan.steps) == 3
                assert not any(row["type"] == "human_interaction" for row in rows)
        elif proposal and not recover:
            assert adapter.current_plan is None
            assert sum(row["type"] == "human_interaction" for row in rows) == 1
            assert "Verify input" in result
        else:
            assert result == "Done"
            assert not any(row["type"] == "human_interaction" for row in rows)
            assert adapter.current_step_index == 2
            assert all(step.status == "completed" for step in adapter.current_plan.steps)
            updates = [json.loads(row["content"]) for row in rows if row["type"] == "plan_step_update"]
            assert updates == [{"step_id": "a", "status": "completed"},
                               {"step_id": "b", "status": "in_progress"},
                               {"step_id": "b", "status": "completed"}]
        if recover:
            errors = [row for row in rows if row.get("error_code") == "planning_registration_required"]
            assert errors and "require_confirmation=False" in errors[0]["content"]
        plan_rows = [row for row in rows if row["type"] in {"plan", "plan_step_update"}]
        assert all(row["agent_core"] == "jiuwen" for row in plan_rows)
        assert [row["sequence"] for row in plan_rows] == sorted({row["sequence"] for row in plan_rows})
        assert context._checkpoint_plan_id is None
        assert closed.call_count == len(responses)
    finally:
        adapter.close()
        try:
            assert not asyncio.run(manager.shutdown(timeout=5)).stuck_execution_ids
        finally:
            fallback = asyncio.run(shutdown_default_agent_thread_manager(timeout=5))
            assert fallback is None or not fallback.stuck_execution_ids
