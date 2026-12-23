# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the real CodeAgent loop with a deterministic model and executor."""
import json
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from smolagents import Tool
from smolagents.models import ChatMessage, Model

from nexent.core.agents.context import ContextManager, ContextManagerConfig
from nexent.core.agents.cores.smolagents.context import ManagedContextRuntime
from nexent.core.agents.cores.smolagents.core_agent import CoreAgent
from nexent.core.concurrency.cancellation import RunTerminated
from nexent.core.utils.observer import MessageObserver

FORM = [{"id": "scope", "type": "text", "title": "Which region?"}]
CODE = f"ask_user(questions={FORM!r})"


class ScriptedModel(Model):
    def __init__(self, outputs):
        super().__init__()
        self.outputs = iter(outputs)
        self.calls = []
        self.on_call = lambda: None

    def generate(self, messages, **kwargs):
        self.calls.append(messages)
        self.on_call()
        return ChatMessage(role="assistant", content=next(self.outputs))


class RecordTool(Tool):
    name = "record"
    description = "Record one action for verification."
    inputs = {}
    output_type = "string"

    def __init__(self):
        super().__init__()
        self.calls = 0

    def forward(self):
        self.calls += 1
        return "recorded"


@pytest.fixture
def build_agent():
    def build(outputs, tools=None, *, context_window=128000, **kwargs):
        observer = MessageObserver()
        plan_scope = kwargs.pop("plan_scope", None)
        plan_redis = kwargs.pop("redis_client", None)
        model = ScriptedModel(outputs)
        agent = CoreAgent(
            observer=observer, model=model, tools=tools or [], enable_clarification=True,
            context_runtime=ManagedContextRuntime(ContextManager(ContextManagerConfig(
                context_window_tokens=context_window, effective_input_limit_tokens=context_window,
            ))),
            verbosity_level=0, **kwargs,
        )
        agent._test_plan_scope, agent._test_plan_redis = plan_scope, plan_redis
        return agent, model, observer
    return build


def events(observer):
    return [json.loads(message) for message in observer.get_cached_message()]


@pytest.mark.parametrize("prefix", [
    "",
    "思考：缺少地区信息，需要询问用户。\n\n代码：\n",
    "Think: Ask for the region.\nCode:\n",
    "I need to ask for the region.\n",
    "<think>Ask for the region.</think>\n",
])
def test_clarification_ends_run_without_executor_verifier_or_next_model_call(build_agent, prefix):
    agent, model, observer = build_agent([f"{prefix}<code>{CODE}</code>"])
    executor = MagicMock(wraps=agent.python_executor)
    agent.python_executor = executor
    verifier = MagicMock()
    agent.verification_controller.verify_final_answer = verifier
    result = agent.run("Analyze sales", max_steps=1)
    assert str(result) == "1. Which region?"
    assert len(model.calls) == 1
    executor.assert_not_called()
    verifier.assert_not_called()
    cards = [event for event in events(observer) if event["type"] == "human_interaction"]
    assert len(cards) == 1
    assert isinstance(cards[0]["content"], dict)
    assert cards[0]["content"]["schema_version"] == 1
    assert cards[0]["content"]["questions"][0]["title"] == "Which region?"
    assert agent.step_number == 2
    assert agent.memory.steps[-1].is_final_answer


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("structured", [False, True])
def test_explicit_delegation_accepts_root_clarification_before_dispatch(build_agent, strict, structured):
    output = json.dumps({"code": CODE}) if structured else f"<code>{CODE}</code>"
    agent, model, observer = build_agent([output], enable_protocol_repair_retry=strict)
    agent._use_structured_outputs_internally = structured
    agent._delegation_collaborators = [SimpleNamespace(name="delegate", display_name="Worker", invocation_name=None)]
    agent.python_executor = MagicMock(wraps=agent.python_executor)

    assert str(agent.run("Call the subagent delegate to analyze sales", max_steps=1)) == "1. Which region?"
    assert agent._delegation.pending and not agent._delegation.dispatched
    assert len(model.calls) == 1
    agent.python_executor.assert_not_called()
    assert len([event for event in events(observer) if event["type"] == "human_interaction"]) == 1


@pytest.mark.parametrize("output", [
    f"<code>record(); {CODE}</code>",
    f"<code>x = {CODE}; print(other)</code>",
    f"<code>{CODE}; record()</code>",
    f"<code>record()</code>\n<code>{CODE}</code>",
    f"<code>{CODE}</code>\n<code>record()</code>",
])
def test_mixed_actions_are_not_partially_executed(build_agent, output):
    tool = RecordTool()
    agent, model, observer = build_agent([output, f"<code>{CODE}</code>"], [tool])
    assert str(agent.run("Help")) == "1. Which region?"
    assert tool.calls == 0
    assert len(model.calls) == 2
    assert sum(event["type"] == "human_interaction" for event in events(observer)) == 1


def test_structured_model_output_uses_same_terminal_parser(build_agent):
    agent, model, _ = build_agent([json.dumps({"code": CODE})], enable_protocol_repair_retry=True)
    agent._use_structured_outputs_internally = True
    assert str(agent.run("Help")) == "1. Which region?"
    assert len(model.calls) == 1


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("explicit_delegation", [False, True])
def test_invalid_options_get_schema_feedback_before_repair(build_agent, strict, explicit_delegation):
    question = {
        "id": "scope", "type": "single_choice", "title": "Which scope?",
        "options": [{"id": f"item_{index}", "label": f"Item {index}"} for index in range(13)],
    }
    agent, model, observer = build_agent([
        f"思考：需要确认范围。\n代码：\n<code>ask_user(questions={[question]!r})</code>",
        f"<code>{CODE}</code>",
    ], enable_protocol_repair_retry=strict)
    task = "Help"
    if explicit_delegation:
        agent._delegation_collaborators = [SimpleNamespace(name="delegate", display_name="Worker", invocation_name=None)]
        task = "Call the subagent delegate to analyze sales"
    agent.python_executor = MagicMock(wraps=agent.python_executor)
    assert str(agent.run(task)) == "1. Which region?"
    assert len(model.calls) == 2
    agent.python_executor.assert_not_called()
    if explicit_delegation:
        assert agent._delegation.pending and not agent._delegation.dispatched
        assert agent._delegation.corrections == 1
    feedback = "\n".join(
        str(message.get("content") if isinstance(message, dict) else message.content)
        for message in model.calls[1]
    )
    assert "questions.0.options: too_long" in feedback
    assert "2-12 options" in feedback
    assert sum(event["type"] == "human_interaction" for event in events(observer)) == 1


@pytest.mark.parametrize("strict", [False, True])
def test_invalid_pre_delegation_clarification_respects_correction_limit(build_agent, strict):
    from nexent.core.agents.cores.smolagents.output_protocol import ModelOutputProtocolExhaustedError

    agent, model, observer = build_agent(
        [f"<code>{CODE}; record()</code>"] * 3, enable_protocol_repair_retry=strict,
    )
    agent._delegation_collaborators = [SimpleNamespace(name="delegate", display_name="Worker", invocation_name=None)]
    agent.python_executor = MagicMock(wraps=agent.python_executor)

    with pytest.raises(ModelOutputProtocolExhaustedError, match="DELEGATION_REQUIRED"):
        agent.run("Call the subagent delegate to analyze sales")

    assert len(model.calls) == 2
    assert agent._delegation.pending and agent._delegation.corrections == 1
    agent.python_executor.assert_not_called()
    assert not any(event["type"] == "human_interaction" for event in events(observer))


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("suffix", ["", "\nprint(result)"])
def test_assigned_form_emits_one_card_without_any_execution(build_agent, strict, suffix):
    agent, model, observer = build_agent(
        [f"<code>result = {CODE}{suffix}</code>"], enable_protocol_repair_retry=strict,
    )
    executor = MagicMock(wraps=agent.python_executor)
    agent.python_executor = executor
    assert str(agent.run("Help", max_steps=1)) == "1. Which region?"
    assert len(model.calls) == 1
    executor.assert_not_called()
    assert sum(event["type"] == "human_interaction" for event in events(observer)) == 1


@pytest.mark.parametrize("language,marker", [("zh", "重试"), ("en", "retry")])
def test_legacy_invalid_forms_stop_after_three_and_next_run_can_recover(build_agent, language, marker):
    invalid = f"<code>{CODE}; record()</code>"
    agent, model, observer = build_agent([invalid] * 4 + [f"<code>{CODE}</code>"])
    agent.lang = language
    executor = MagicMock(wraps=agent.python_executor)
    agent.python_executor = executor
    result = str(agent.run("Keep my original requirements", max_steps=5))
    assert marker in result
    assert len(model.calls) == 3
    executor.assert_not_called()
    assert not any(event["type"] == "human_interaction" for event in events(observer))
    assert str(agent.run("Retry the original request")) == "1. Which region?"
    assert len(model.calls) == 5
    assert sum(event["type"] == "human_interaction" for event in events(observer)) == 1


def test_successful_business_action_resets_consecutive_clarification_failures(build_agent):
    invalid = f"<code>{CODE}; record()</code>"
    tool = RecordTool()
    agent, model, observer = build_agent(
        [invalid, invalid, "<code>record()</code>", invalid, invalid, f"<code>{CODE}</code>"], [tool],
    )
    assert str(agent.run("Help", max_steps=6)) == "1. Which region?"
    assert len(model.calls) == 6
    assert tool.calls == 1
    assert sum(event["type"] == "human_interaction" for event in events(observer)) == 1


def test_cancellation_preempts_legacy_invalid_form_repair(build_agent, monkeypatch):
    from nexent.core.agents.cores.smolagents import core_agent

    agent, model, observer = build_agent([f"<code>{CODE}; record()</code>"])
    extract = core_agent.extract_clarification_form

    def cancel_during_validation(code, tool_name):
        try:
            return extract(code, tool_name)
        finally:
            agent.stop_event.set()

    monkeypatch.setattr(core_agent, "extract_clarification_form", cancel_during_validation)
    executor = MagicMock(wraps=agent.python_executor)
    agent.python_executor = executor
    with pytest.raises(RunTerminated):
        agent.run("Help")
    assert len(model.calls) == 1
    executor.assert_not_called()
    assert not any(event["type"] == "human_interaction" for event in events(observer))


def test_strict_invalid_forms_keep_existing_three_generation_limit(build_agent):
    from nexent.core.agents.cores.smolagents.output_protocol import ModelOutputProtocolExhaustedError

    agent, model, observer = build_agent(
        [f"<code>{CODE}; record()</code>"] * 3, enable_protocol_repair_retry=True,
    )
    executor = MagicMock(wraps=agent.python_executor)
    agent.python_executor = executor
    with pytest.raises(ModelOutputProtocolExhaustedError):
        agent.run("Keep the original creation requirements")
    assert len(model.calls) == 3
    executor.assert_not_called()
    assert not any(event["type"] == "human_interaction" for event in events(observer))


def test_stop_after_generation_publishes_no_card_or_extra_model_call(build_agent):
    agent, model, observer = build_agent([f"<code>{CODE}</code>"])
    model.on_call = agent.stop_event.set
    with pytest.raises(RunTerminated):
        agent.run("Help", max_steps=1)
    assert len(model.calls) == 1
    assert all(event["type"] != "human_interaction" for event in events(observer))


def test_stopped_last_step_never_calls_max_step_summary(build_agent):
    tool = RecordTool()
    agent, model, _ = build_agent(["<code>record()</code>"], [tool])
    tool.forward = lambda: agent.stop_event.set()
    agent._handle_max_steps_reached = MagicMock()
    with pytest.raises(RunTerminated):
        agent.run("Help", max_steps=1)
    assert len(model.calls) == 1
    agent._handle_max_steps_reached.assert_not_called()


def test_planning_form_does_not_advance_unfinished_plan(build_agent):
    agent, model, _ = build_agent([f"<code>{CODE}</code>"], enable_planning=True)
    plan = SimpleNamespace(steps=[SimpleNamespace(status="in_progress")])
    model.on_call = lambda: None
    agent._implicit_advance_step = MagicMock()
    agent.run("Help")
    agent._implicit_advance_step.assert_not_called()
    assert plan.steps[0].status == "in_progress"


def test_cancel_exception_bypasses_ordinary_exception_handlers():
    assert issubclass(RunTerminated, BaseException)
    assert not issubclass(RunTerminated, Exception)


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_output", [False, True])
async def test_worker_drains_card_or_terminal_protocol_error(monkeypatch, invalid_output):
    from nexent.core.agents.contracts.config import AgentConfig
    from nexent.core.agents.contracts.run import AgentRunInfo
    from nexent.core.agents.cores.smolagents.agent import NexentAgent
    from nexent.core.agents.orchestration.entry import agent_run
    from nexent.core.concurrency import LanePolicy, ThreadManager

    model = ScriptedModel(["bare answer"] * 3 if invalid_output else [f"思考：请用户补充信息。\n代码：\n<code>{CODE}</code>"])
    monkeypatch.setattr(NexentAgent, "create_model", lambda *_: model)
    manager = ThreadManager(service_name="clarification-test", lane_policies={
        "agent-run": LanePolicy(name="agent-run", max_workers=1, max_queue_size=0),
    })
    manager.start()
    info = AgentRunInfo(query="Analyze sales", model_config_list=[], observer=MessageObserver(), stop_event=threading.Event(),
                        agent_config=AgentConfig(
                            name="root", description="test", model_name="test", tools=[],
                            enable_protocol_repair_retry=invalid_output,
                        ))
    try:
        chunks = []

        async def drain():
            async for chunk in agent_run(info, thread_manager=manager):
                chunks.append(json.loads(chunk))

        await drain()
        if invalid_output:
            assert info.thread_future.exception() is None
            assert info.attempt_outcome == "completed"
            assert not any(chunk["type"] == "error" for chunk in chunks)
            assert [chunk["content"] for chunk in chunks if chunk["type"] == "final_answer"] == ["bare answer"]
            assert len(model.calls) == 3
        else:
            assert info.attempt_outcome == "completed"
            assert sum(chunk["type"] == "human_interaction" for chunk in chunks) == 1
            assert [chunk["content"] for chunk in chunks if chunk["type"] == "final_answer"] == ["1. Which region?"]
            assert len(model.calls) == 1
        assert info.thread_future.done()
        assert manager.snapshot().active_count == 0
    finally:
        await manager.shutdown(timeout=1)


@pytest.mark.parametrize("action", ["block", "mask"])
def test_clarification_uses_existing_content_guardrail(build_agent, action):
    agent, model, observer = build_agent([f"<code>{CODE}</code>"])
    engine = MagicMock()
    engine.check_input.return_value.effective_action = "pass"
    engine.check_tool_args.return_value = SimpleNamespace(
        effective_action=action, verification_result=SimpleNamespace(), message="filtered",
        matched_texts=["Which region?"], rule_name="test-rule", masked_args=None,
        masked_kwargs={"questions": [{"id": "scope", "type": "text", "title": "Filtered question"}]},
    )
    agent.verification_controller.guardrail_engine = engine
    agent.verification_controller.emit = MagicMock()
    result = str(agent.run("Help"))
    cards = [event for event in events(observer) if event["type"] == "human_interaction"]
    engine.check_tool_args.assert_called_once()
    assert len(model.calls) == 1
    if action == "block":
        assert not cards
        assert "test-rule" in result
        assert agent.verification_controller.pending_tool_block_refusal is None
    else:
        assert len(cards) == 1
        assert cards[0]["content"]["questions"][0]["title"] == "Filtered question"
        assert result == "1. Filtered question"


def test_clarification_small_window_remains_advisory_before_inference(build_agent, monkeypatch):
    """An over-window estimate still reaches inference without pre-send compression."""
    agent, model, observer = build_agent([f"<code>{CODE}</code>"], context_window=1000)
    manager = agent.context_runtime.context_manager
    summary = MagicMock(side_effect=AssertionError("Unexpected pre-send summary"))
    monkeypatch.setattr(manager._llm, "generate_summary", summary)
    result = str(agent.run("Help with " * 1000, max_steps=1))
    assert len(model.calls) == 1
    assert manager._message_tokens(model.calls[0]) > manager.config.context_window_tokens == 1000
    summary.assert_not_called()
    assert result == "1. Which region?"
    assert len([event for event in events(observer) if event["type"] == "human_interaction"]) == 1


def _planning_tools():
    from tools.mcp.nl2agent.plan_tools import CreatePlanTool, UpdatePlanTool
    return CreatePlanTool(), UpdatePlanTool()


def _wire_plan(agent, create, update):
    from runtime.agentos.planning import PlanningRun
    context = PlanningRun(scope=getattr(agent, "_test_plan_scope", None),
        redis_client=getattr(agent, "_test_plan_redis", None), stop_event=agent.stop_event, language=agent.lang)
    agent.local_tool_context = context
    create.forward = lambda title, steps, require_confirmation=True: context.invoke(
        "create_plan", title=title, steps=steps, require_confirmation=require_confirmation)
    update.forward = lambda step_id, status: context.invoke("update_plan", step_id=step_id, status=status)


def test_plan_proposal_is_terminal_pending_and_zero_business_execution(build_agent):
    create, update = _planning_tools()
    record = RecordTool()
    plan = [{'id': 'one', 'title': 'Produce report', 'description': 'Report with checked results'}]
    code = f"create_plan(title='Report', steps={plan!r})"
    agent, model, observer = build_agent([f'<code>record(); {code}</code>', f'<code>{code}</code>'],
                                       [create, update, record], enable_planning=True)
    _wire_plan(agent, create, update)
    executor = MagicMock(wraps=agent.python_executor)
    agent.python_executor = executor
    agent.run('Prepare and review the report plan')
    assert record.calls == 0
    executor.assert_not_called()
    assert len(model.calls) == 2
    data = events(observer)
    plans = [json.loads(event['content']) for event in data if event['type'] == 'plan']
    assert len(plans) == 1 and plans[0]['steps'][0]['status'] == 'pending'
    assert len([event for event in data if event['type'] == 'human_interaction']) == 1
    assert agent.current_plan is None


def test_model_selected_registration_continues_without_confirmation_and_no_implicit_completion(build_agent):
    create, update = _planning_tools()
    plan = [{'id': 'one', 'title': 'Produce report', 'description': 'Report with checked results'}]
    outputs = [f"<code>create_plan(title='Edited report', steps={plan!r}, require_confirmation=False)</code>",
               '<final_answer>Stopped before producing the report.</final_answer>']
    agent, model, observer = build_agent(outputs, [create, update], enable_planning=True)
    _wire_plan(agent, create, update)
    agent.run('Execute the edited final plan I confirm in this turn')
    assert len(model.calls) == 2
    assert not [event for event in events(observer) if event['type'] == 'human_interaction']
    assert agent.current_plan.title == 'Edited report'
    assert agent.current_plan.steps[0].status == 'in_progress'
    assert agent.current_step_index == agent.current_plan.current_step_index == 0


def test_active_owner_recovers_exact_latest_checkpoint_and_rejects_stale_after_failure(build_agent):
    create, update = _planning_tools()
    agent, _, observer = build_agent([], [create, update], enable_planning=True)
    _wire_plan(agent, create, update)
    cache = {}
    redis = MagicMock()
    redis.setex.side_effect = lambda key, ttl, value: cache.__setitem__(key, value) or True
    redis.get.side_effect = lambda key: cache.get(key)
    agent.local_tool_context.begin("probe", lambda kind, content: observer.add_message("", kind, content))
    agent.local_tool_context.plan_repo._redis = redis
    agent.local_tool_context._plan_scope = dict(tenant_id='tenant', user_id='user', conversation_id=1,
                             run_id='real-run', invocation_id='invocation')
    plan = [{'id': str(i), 'title': f'Output {i}', 'description': f'Produce checked output {i}'} for i in range(2)]
    create.forward('Confirmed', plan, require_confirmation=False)
    agent.local_tool_context.current_plan = None
    update.forward('0', 'completed')
    assert agent.current_plan.current_step_index == agent.current_step_index == 1
    assert agent.current_plan.steps[1].status == 'in_progress'
    stored = json.loads(next(iter(cache.values())))
    assert stored['revision'] == 2 and stored['plan']['current_step_index'] == 1
    redis.setex.side_effect = RuntimeError('storage unavailable')
    update.forward('1', 'completed')
    assert not agent.local_tool_context._plan_recoverable
    agent.local_tool_context.current_plan = None
    with pytest.raises(RuntimeError, match='No active plan'):
        update.forward('1', 'completed')


def test_closing_execution_generator_invalidates_checkpoint_owner(build_agent):
    create, update = _planning_tools()
    plan = [{'id':'one', 'title':'Report', 'description':'Produce checked report'}]
    outputs = [f"<code>create_plan(title='Confirmed', steps={plan!r}, require_confirmation=False)</code>",
               '<final_answer>Not executed.</final_answer>']
    agent, _, _ = build_agent(outputs, [create, update], enable_planning=True,
        redis_client=MagicMock(), plan_scope=dict(tenant_id='tenant',user_id='user',conversation_id=1,run_id='run'))
    _wire_plan(agent, create, update)
    stream = agent.run('Execute the confirmed plan', stream=True)
    for _ in range(10):
        next(stream)
        if agent.current_plan is not None:
            break
    assert agent.local_tool_context._plan_recoverable is True
    stream.close()
    assert agent.local_tool_context._plan_recoverable is False
    assert agent.current_plan.steps[0].status == 'in_progress'
    assert agent.local_tool_context._checkpoint_plan_id is None and agent.local_tool_context._plan_scope is None
    with pytest.raises(RuntimeError, match='active planning'):
        update.forward('one', 'completed')


@pytest.mark.parametrize("proposal", [False, True])
def test_real_backend_langchain_binding_controls_the_codeagent_turn(build_agent, proposal):
    from runtime.agentos.planning import PlanningRun
    from nexent.core.agents.resources.tools import ToolResources

    context = PlanningRun()
    tools = [ToolResources.create_langchain_tool(SimpleNamespace(), config) for config in context.tool_configs()]
    steps = [{"id": "a", "title": "Output", "description": "Verify output"}]
    outputs = [f"<code>create_plan(title='Run', steps={steps!r}, require_confirmation={proposal!r})</code>"]
    if not proposal:
        outputs.extend(["<code>update_plan(step_id='a', status='completed')</code>",
                        "<final_answer>Done</final_answer>"])
    agent, model, observer = build_agent(outputs, tools, enable_planning=True, local_tool_context=context)
    result = str(agent.run("Review only" if proposal else "Execute the plan I confirm now"))
    rows = events(observer)
    assert all(tool._nexent_execute_on_host is True for tool in tools)
    assert context._plan_closed
    if proposal:
        assert len(model.calls) == 1 and "Verify output" in result
        assert context.current_plan is None
        assert [row["type"] for row in rows if row["type"] in {"plan", "human_interaction"}] == ["plan", "human_interaction"]
    else:
        assert len(model.calls) == 3 and result == "Done"
        assert context.current_step_index == 1 and context.current_plan.steps[0].status == "completed"
        assert not any(row["type"] == "human_interaction" for row in rows)
