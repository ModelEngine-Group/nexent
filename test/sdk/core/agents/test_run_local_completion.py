# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Actual sender pairing and independent, run-local CM replacement boundaries."""

import asyncio
import json
from concurrent.futures import Future
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace

import pytest
from smolagents.memory import ActionStep, TaskStep
from smolagents.monitoring import Timing
from test_jiuwen_context import make_bridge
from test_jiuwen_model_service import saved_profile as saved_profile

from nexent.core.agents.context import ContextItem, ContextItemInput, ContextManager, ContextManagerConfig
from nexent.core.agents.cores.jiuwen.context import SummaryModel
from nexent.core.agents.cores.jiuwen.model import JiuwenServiceModel
from nexent.core.agents.cores.jiuwen.protocol import PROTOCOL_INSTRUCTION
from nexent.core.agents.cores.smolagents.context import ManagedContextRuntime
from nexent.core.concurrency import RunCancellationScope
from nexent.core.model_service.compatibility.legacy_chat_model import LegacyChatModel
from nexent.core.model_service.http_contracts import ModelTransportError, RawHttpResponse
from nexent.core.model_service.service import ModelService
from nexent.core.model_service.sse import SSEEvent


class Sender:
    def __init__(self, counts, retry=False):
        self.counts, self.retry = counts, retry
        self.bodies = []
        self.summary_count = 0
        self.first_tool_call = False

    def freeze_credentials(self, _request):
        return self

    def invoke(self, request, **kwargs):
        body = json.loads(request.body_bytes)
        self.bodies.append(deepcopy(body))
        if self.retry:
            self.retry = False
            raise ModelTransportError("HTTP_TIMEOUT")
        summary = "Conversation content to summarize:" in json.dumps(body)
        if summary:
            self.summary_count += 1
        text = "LOCAL_COMPACT_VIEW" if summary else "VISIBLE_ACCEPTED_OUTPUT"
        usage = {"prompt_tokens": self.counts[0], "completion_tokens": self.counts[1],
                 "prompt_tokens_details": {"cached_tokens": 60}}
        usage = {key: value for key, value in usage.items() if value is not None}
        if body.get("stream"):
            return [SSEEvent(json.dumps({"choices": [{"index": 0, "delta": {"content": text, "reasoning_content": "PRIVATE_THOUGHT"},
                                                      "finish_reason": None}]})),
                    SSEEvent(json.dumps({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                                         "usage": usage})), SSEEvent("[DONE]")]
        message = {"role": "assistant", "content": text, "reasoning_content": "PRIVATE_THOUGHT"}
        if self.first_tool_call and not summary:
            self.first_tool_call = False
            message["tool_calls"] = [{"id": "new-call", "type": "function", "function": {
                "name": "add", "arguments": '{"a":2,"b":3}'}}]
        return RawHttpResponse(200, {}, json.dumps({"choices": [{"index": 0,
            "message": message, "finish_reason": "tool_calls" if message.get("tool_calls") else "stop"}],
            "usage": usage}).encode())

    async def ainvoke(self, request, **kwargs):
        return self.invoke(request, **kwargs)

    @contextmanager
    def stream(self, request, **kwargs):
        yield iter(self.invoke(request, **kwargs))


def old_items():
    return [ContextItem.from_input(ContextItemInput(id="persisted:10", type="history_summary", content={
                "unit_id": 10, "summary": {"markdown": "PRIOR_PERSISTED_SUMMARY"},
                "covered_through_message_id": 2})),
            ContextItem.from_input(ContextItemInput(id="old-turn", type="conversation_turn", content={
                "user_message": "OLD_HISTORY_TASK " * 100, "assistant_final_answer": "OLD_HISTORY_ANSWER",
                "user_message_id": 3, "assistant_message_id": 4}))]


def submit(_lane, _spec, work, *args):
    future = Future()
    try:
        future.set_result(work(*args))
    except BaseException as error:
        future.set_exception(error)
    return SimpleNamespace(future=future)


def setup_core(core, profile, counts, *, retry=False, history=True):
    sender = Sender(counts, retry)
    policy = SimpleNamespace(max_attempts=2, calculate_backoff=lambda _attempt: 0)
    service = ModelService(lambda _profile: sender, retry_policy=policy)
    items = old_items() if history else []
    if core == "jiuwen":
        bridge, info = make_bridge("adaptive_compact", items)
        info.query = "CURRENT_TASK " + "x" * 3000
        bridge.manager.submit.side_effect = submit
        def accept(event):
            model.observed_input = event.message._agent_input
            bridge.accepted_response(event.message, model.last_native_message)
        model = JiuwenServiceModel(service, profile, bridge.scope, prepare_messages=bridge.prepare_messages,
            on_event=accept)
        bridge.summary_model = SummaryModel(model)
        bridge.context_manager._request_token_estimator = bridge._estimate_wire
        bridge.context_manager.config.effective_input_limit_tokens = 1000
        bridge.context_manager.config.compaction_trigger_threshold_tokens = 100
        bridge.context_manager.config.compaction_target_tokens = 1000
        return sender, bridge, model, info
    config = ContextManagerConfig(context_window_tokens=1000, effective_input_limit_tokens=1000,
        compaction_trigger_threshold_tokens=100, compaction_target_tokens=500,
        policy_layers={"agent": {"processing_mode": "adaptive_compact"}})
    managed = ManagedContextRuntime(ContextManager(config), items)
    model = LegacyChatModel(profile, service, cancellation_scope=RunCancellationScope())
    memory = SimpleNamespace(steps=[TaskStep(task="CURRENT_TASK " + "x" * 3000)])
    managed.prepare_run(memory=memory, fallback_system_prompt="FIXED_POLICY")
    return sender, managed, model, memory


@pytest.mark.asyncio
@pytest.mark.parametrize("core, text_protocol", [
    ("jiuwen", False), ("jiuwen", True), ("smolagents", False),
], ids=["jiuwen-native", "jiuwen-text", "smolagents"])
async def test_explicit_overflow_rebuilds_the_same_step_with_current_task_intact(
    saved_profile, core, text_protocol, monkeypatch
):
    if text_protocol:
        caps = saved_profile.capabilities
        saved_profile = saved_profile.model_copy(update={
            "capabilities": caps.model_copy(update={"tools": caps.tools.model_copy(update={"status": "unsupported"})}),
        })
    sender, runtime, model, state = setup_core(core, saved_profile, (1, 1))
    statuses = []
    runtime.context_manager.config.defer_completed_turn_compaction = True
    runtime.context_manager.config.history_summary_status_sink = statuses.append
    original = sender.invoke

    def invoke(request, **kwargs):
        if not sender.bodies:
            sender.bodies.append(json.loads(request.body_bytes))
            raise ModelTransportError("HTTP_STATUS_ERROR", response=RawHttpResponse(
                400, {}, b'{"error":{"code":"context_length_exceeded"}}',
            ))
        return original(request, **kwargs)

    monkeypatch.setattr(sender, "invoke", invoke)
    if core == "jiuwen":
        model.text_protocol = text_protocol
        model.context_recovery = runtime
        await model.invoke([{"role": "system", "content": "FIXED_POLICY"},
                            {"role": "user", "content": state.query}])
    else:
        prepared = runtime.prepare_step(model=model, memory=state, current_run_start_idx=0)
        response = model(prepared.messages)
        response.nexent_context_accepted = True
        runtime.complete_step(model=model, memory=state, current_run_start_idx=0, response=response)

    assert len(sender.bodies) == 3
    assert sender.summary_count == 1
    final = json.dumps(sender.bodies[-1], ensure_ascii=False)
    assert all(text in final for text in ("LOCAL_COMPACT_VIEW", "CURRENT_TASK", "FIXED_POLICY"))
    if text_protocol:
        assert PROTOCOL_INSTRUCTION in str(sender.bodies[-1]["messages"][0]["content"])
    assert "OLD_HISTORY_TASK" not in final
    assert runtime.context_manager._agent_history.content["summary"]["markdown"] == "LOCAL_COMPACT_VIEW"
    assert [event["status"] for event in statuses] == ["compacting", "ready", "accepted"]
    assert statuses[-1]["persist_status"] == "not_configured"
    assert statuses[-1]["trigger"] == "provider_overflow_recovery"
    assert statuses[-1]["covered_through_message_id"] == 4
    assert statuses[-1]["previous_summary_unit_id"] == 10
    assert 0 <= statuses[-1]["history_tokens_after"] < statuses[-1]["history_tokens_before"]


@pytest.mark.asyncio
@pytest.mark.parametrize("core", ["jiuwen", "smolagents"])
@pytest.mark.parametrize("overflow", ["none", "continuation", "explicit_window"])
async def test_truncated_plain_text_continues_without_resending_tools(saved_profile, core, overflow, monkeypatch):
    sender, runtime, model, state = setup_core(core, saved_profile, (1, 1))
    original = sender.invoke

    def invoke(request, **kwargs):
        body = json.loads(request.body_bytes)
        if len(sender.bodies) == 1 and overflow == "continuation":
            sender.bodies.append(body)
            raise ModelTransportError("HTTP_STATUS_ERROR", response=RawHttpResponse(
                400, {}, b'{"error":{"code":"context_length_exceeded"}}',
            ))
        if sender.bodies:
            return original(request, **kwargs)
        sender.bodies.append(body)
        finish = {"finish_reason": "length"}
        if overflow == "explicit_window":
            finish["finish_details"] = {"code": "context_length_exceeded"}
        if body.get("stream"):
            return [
                SSEEvent(json.dumps({"choices": [{"index": 0, "delta": {"content": "The first sentence. "},
                                                  "finish_reason": None}]})),
                SSEEvent(json.dumps({"choices": [{"index": 0, "delta": {}, **finish}]})),
                SSEEvent("[DONE]"),
            ]
        return RawHttpResponse(200, {}, json.dumps({"choices": [{
            "index": 0, "message": {"role": "assistant", "content": "The first sentence. "},
            **finish,
        }]}).encode())

    monkeypatch.setattr(sender, "invoke", invoke)
    if core == "jiuwen":
        model.context_recovery = runtime
        response = await model.invoke([{"role": "user", "content": state.query}])
    else:
        prepared = runtime.prepare_step(model=model, memory=state, current_run_start_idx=0)
        response = model(prepared.messages)

    assert response.content == "The first sentence. VISIBLE_ACCEPTED_OUTPUT"
    assert len(sender.bodies) == {"none": 2, "continuation": 4, "explicit_window": 3}[overflow]
    assert "tools" not in sender.bodies[-1]
    assert "The first sentence. " in json.dumps(sender.bodies[-1]["messages"])
    assert runtime.context_manager._agent_continuation_used is True


@pytest.mark.asyncio
@pytest.mark.parametrize("core", ["jiuwen", "smolagents"])
@pytest.mark.parametrize("retry", [False, True])
async def test_actual_attempt_material_and_next_send_keep_uncovered_tail(saved_profile, core, retry):
    sender, runtime, model, state = setup_core(core, saved_profile, (70, 30), retry=retry)
    sink = []
    runtime.context_manager.config.history_summary_sink = sink.append
    if core == "jiuwen":
        messages = [{"role": "system", "content": "FIXED_POLICY"}, {"role": "user", "content": state.query}]
        await model.invoke(messages)
        await asyncio.wrap_future(runtime._maintenance_execution.future)
        response = model.last_message
        snapshot = model.observed_input
    else:
        prepared = runtime.prepare_step(model=model, memory=state, current_run_start_idx=0)
        response = model(prepared.messages)
        snapshot = response.raw._agent_input
        response.nexent_context_accepted = True
        state.steps.append(ActionStep(step_number=1, model_output=response.content,
            observations="LATER_TOOL_RESULT", timing=Timing(start_time=0)))
        runtime.complete_step(model=model, memory=state, current_run_start_idx=0, response=response)
        response = response.raw
    assert response._agent_input is None
    assert snapshot.attempt == (2 if retry else 1)
    assert snapshot is not None and "_agent_input" not in response.model_dump_json()
    assert sender.summary_count == 1 and sink == []
    summary_body = sender.bodies[-1]
    summary_text = "\n".join(m["content"] if isinstance(m["content"], str) else
                             "".join(p.get("text", "") for p in m["content"] or [])
                             for m in summary_body["messages"])
    actual = sender.bodies[1 if retry else 0]
    assert summary_body["messages"][1:-2] == [m for m in actual["messages"] if m["role"] != "system"]
    assert summary_body["messages"][-2]["role"] == "assistant"
    assert response.content_parts[0]["text"] in str(summary_body["messages"][-2]["content"])
    assert summary_body["messages"][-1]["role"] == "user"
    assert "LATER_TOOL_RESULT" not in summary_text and "PRIVATE_THOUGHT" not in summary_text
    assert summary_text.count("PRIOR_PERSISTED_SUMMARY") == 1
    assert "<completed_action_history" not in summary_text
    assert runtime.context_manager.consume_history_summary_event() is None
    if core == "jiuwen":
        await model.invoke([*messages, {"role": "assistant", "content": "VISIBLE_ACCEPTED_OUTPUT"},
                            {"role": "user", "content": "LATER_TOOL_RESULT"}])
    else:
        prepared = runtime.prepare_step(model=model, memory=state, current_run_start_idx=0)
        model(prepared.messages)
    next_main = next(body for body in reversed(sender.bodies)
                     if "Conversation content to summarize:" not in json.dumps(body))
    rendered = json.dumps(next_main)
    assert "LOCAL_COMPACT_VIEW" in rendered and "LATER_TOOL_RESULT" in rendered and "CURRENT_TASK" in rendered
    assert "FIXED_POLICY" in rendered and "OLD_HISTORY_TASK" not in rendered
    assert "PRIOR_PERSISTED_SUMMARY" not in rendered and sink == []
    fresh = ContextManager().prepare_items_context("", items=old_items())
    assert "PRIOR_PERSISTED_SUMMARY" in str(fresh.items) and "LOCAL_COMPACT_VIEW" not in str(fresh.items)


@pytest.mark.asyncio
@pytest.mark.parametrize("core", ["jiuwen", "smolagents"])
@pytest.mark.parametrize("counts,history", [((70, 29), True), ((70, None), True), ((None, 30), True), ((100, 0), False)])
async def test_no_estimate_or_missing_usage_can_force_or_forge_a_summary(saved_profile, core, counts, history):
    sender, runtime, model, state = setup_core(core, saved_profile, counts, history=history)
    runtime.context_manager._message_tokens = lambda _messages: 100000
    if core == "jiuwen":
        await model.invoke([{"role": "user", "content": state.query}])
        await asyncio.wrap_future(runtime._maintenance_execution.future)
    else:
        prepared = runtime.prepare_step(model=model, memory=state, current_run_start_idx=0)
        response = model(prepared.messages)
        response.nexent_context_accepted = True
        runtime.complete_step(model=model, memory=state, current_run_start_idx=0, response=response)
    assert sender.summary_count == 0 and runtime.context_manager._agent_history is None


@pytest.mark.asyncio
@pytest.mark.parametrize("core", ["jiuwen", "smolagents"])
@pytest.mark.parametrize("ending", ["empty", "cancelled", "rejected", "duplicate", "fork"])
async def test_acceptance_cancellation_and_empty_results_never_leak_to_checkpoints(saved_profile, core, ending):
    from nexent.core.agents.context.llm_summary import SummaryResult

    sender, runtime, model, state = setup_core(core, saved_profile, (70, 30))
    if core == "jiuwen":
        accepted = []
        model.on_event = lambda event: accepted.append(event.message)
        await model.invoke([{"role": "user", "content": state.query}])
        response = accepted[-1]
    else:
        prepared = runtime.prepare_step(model=model, memory=state, current_run_start_idx=0)
        response = model(prepared.messages)
        response.nexent_context_accepted = ending != "rejected"
    sink = []
    runtime.context_manager.config.history_summary_sink = sink.append
    calls = []

    def summarize(material, _model, **kwargs):
        calls.append((material, kwargs))
        if ending == "cancelled":
            model.scope.cancel() if core == "jiuwen" else model.cancellation_scope.cancel()
        if ending == "fork":
            fresh = runtime.context_manager.prepare_items_context("", items=old_items())
            runtime.context_manager.assemble_context_items(model=None, run_context=fresh)
        return SummaryResult(summary_text="" if ending == "empty" else "LOCAL_ONLY")

    runtime.context_manager._llm.generate_summary = summarize
    if core == "jiuwen":
        if ending != "rejected":
            runtime.accepted_response(response, model.last_native_message)
            await asyncio.wrap_future(runtime._maintenance_execution.future)
    else:
        runtime.complete_step(model=model, memory=state, current_run_start_idx=0, response=response)
    assert sink == [] and runtime.context_manager.consume_history_summary_event() is None
    assert (runtime.context_manager._agent_history is not None) == (ending == "duplicate")
    if ending == "duplicate":
        if core == "jiuwen":
            runtime.accepted_response(response, model.last_native_message)
            await asyncio.wrap_future(runtime._maintenance_execution.future)
        else:
            runtime.complete_step(model=model, memory=state, current_run_start_idx=0, response=response)
        assert len(calls) == 1
    elif ending == "rejected":
        assert calls == []
    if calls:
        assert calls[0][1]["retry_context_error"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("summary_available", [True, False], ids=["accepted", "empty"])
async def test_native_transaction_closes_before_summary_and_is_kept_as_a_pair(saved_profile, summary_available, mocker):
    from test_jiuwen_model_service import TOOLS

    sender, runtime, model, state = setup_core("jiuwen", saved_profile, (70, 30))
    statuses = []
    runtime.context_manager.config.history_summary_status_sink = statuses.append
    if not summary_available:
        mocker.patch.object(runtime.context_manager._llm, "generate_summary",
                            return_value=SimpleNamespace(summary_text=""))
    sender.first_tool_call = True
    messages = [{"role": "user", "content": state.query}]
    native = await model.invoke(messages, tools=TOOLS)
    assert native.tool_calls[0].id == "new-call"
    assert runtime._maintenance_execution is None and sender.summary_count == 0
    runtime.completed_tool("add", "AFTER_ACCEPTED_TOOL", "local", provider_call_id="new-call")
    await asyncio.wrap_future(runtime._maintenance_execution.future)
    if not summary_available:
        assert [status["status"] for status in statuses] == ["compacting", "idle"]
        assert runtime.context_manager._agent_history is None
        return
    assert [status["status"] for status in statuses] == ["compacting", "accepted"]
    assert 0 <= statuses[-1]["history_tokens_after"] < statuses[-1]["history_tokens_before"]
    assert sender.summary_count == 1
    summary = sender.bodies[-1]
    tool_calls = [call for message in summary["messages"] for call in message.get("tool_calls", ())]
    outputs = [message for message in summary["messages"] if message["role"] == "tool"]
    assert len(tool_calls) == 1 and tool_calls[0]["id"] == "new-call"
    assert outputs == [{"role": "tool", "tool_call_id": "new-call", "content": "AFTER_ACCEPTED_TOOL"}]
    assert "tools" not in summary and "tool_choice" not in summary
    assert "tools" in json.loads(model.observed_input.semantic_json)
    await model.invoke([*messages, {"role": "assistant", "content": "VISIBLE_ACCEPTED_OUTPUT", "tool_calls": [
        {"id": "new-call", "type": "function", "function": {"name": "add", "arguments": '{"a":2,"b":3}'}}]},
        {"role": "tool", "tool_call_id": "new-call", "content": "AFTER_ACCEPTED_TOOL"}], tools=TOOLS)
    body = next(body for body in reversed(sender.bodies)
                if "Conversation content to summarize:" not in json.dumps(body))
    assert [m["tool_call_id"] for m in body["messages"] if m.get("role") == "tool"] == ["new-call"]
    assert [m["tool_calls"][0]["id"] for m in body["messages"] if m.get("tool_calls")] == ["new-call"]
    assert "AFTER_ACCEPTED_TOOL" in json.dumps(body) and "LOCAL_COMPACT_VIEW" in json.dumps(body)


def test_run_local_summary_disables_lossy_context_error_retry():
    from unittest.mock import Mock

    from nexent.core.agents.context.llm_summary import LLMSummary
    from nexent.core.agents.context.step_renderer import StepRenderer

    config = ContextManagerConfig()
    model = Mock(spec=["__call__"], side_effect=ValueError("context length exceeded"))
    result = LLMSummary(config, StepRenderer(config)).generate_summary(
        "COMPLETE_MATERIAL " * 100, model, retry_context_error=False)
    assert result.summary_text is None and model.call_count == 1


def test_optional_execution_view_failure_does_not_block_run_local_history(saved_profile, mocker, caplog):
    sender, runtime, model, memory = setup_core("smolagents", saved_profile, (70, 30))
    prepared = runtime.prepare_step(model=model, memory=memory, current_run_start_idx=0)
    response = model(prepared.messages)
    response.nexent_context_accepted = True
    mocker.patch.object(runtime, "_complete_sent_execution_views", side_effect=RuntimeError("view failed"))
    runtime.complete_step(model=model, memory=memory, current_run_start_idx=0, response=response)
    assert runtime.context_manager._agent_history is not None
    assert sender.summary_count == 1 and "event=context_execution_view_failed" in caplog.text
    assert response.raw._agent_input is None


@pytest.mark.asyncio
@pytest.mark.parametrize("core", ["jiuwen", "smolagents"])
@pytest.mark.parametrize("counts, deferred", [((69, 30), False), ((70, 30), True)])
async def test_final_answer_defers_compaction_until_next_turn(saved_profile, core, counts, deferred):
    async def complete_turn(runtime, model, state):
        if core == "jiuwen":
            answer = await model.invoke([{"role": "user", "content": state.query}])
            runtime.close()
            return runtime.finish_run(answer.content)
        prepared = runtime.prepare_step(model=model, memory=state, current_run_start_idx=0)
        answer = model(prepared.messages)
        answer.nexent_context_accepted = True
        state.steps.append(SimpleNamespace(is_final_answer=True))
        runtime.complete_step(model=model, memory=state, current_run_start_idx=0, response=answer)
        return runtime.finish_run(model=model, memory=state, current_run_start_idx=0, final_output=answer.content)

    sender, runtime, model, state = setup_core(core, saved_profile, counts)
    runtime.context_manager.config.defer_completed_turn_compaction = True
    receipt = await complete_turn(runtime, model, state)
    assert receipt == ({"status": "deferred"} if deferred else None)
    assert len(sender.bodies) == 1
    assert sender.summary_count == 0

    sender, runtime, model, state = setup_core(core, saved_profile, (1, 1))
    config = runtime.context_manager.config
    config.defer_completed_turn_compaction = True
    config.pending_history_summary_message_id = 4 if receipt is not None else None
    statuses = []
    config.history_summary_status_sink = statuses.append
    assert await complete_turn(runtime, model, state) is None
    if not deferred:
        assert len(sender.bodies) == 1 and not statuses
        return

    assert len(sender.bodies) == 2
    source, primary = (json.dumps(body) for body in sender.bodies)
    assert all(text in source for text in ("OLD_HISTORY_TASK", "OLD_HISTORY_ANSWER", "PRIOR_PERSISTED_SUMMARY"))
    assert "CURRENT_TASK" not in source
    assert "LOCAL_COMPACT_VIEW" in primary and "CURRENT_TASK" in primary
    assert "OLD_HISTORY_TASK" not in primary
    assert [status["status"] for status in statuses] == ["compacting", "accepted"]
    assert all(status["display_scope"] == "turn_start" for status in statuses)
    assert statuses[-1]["covered_through_message_id"] == 4
    assert statuses[-1]["previous_summary_unit_id"] == 10
    assert 0 <= statuses[-1]["history_tokens_after"] < statuses[-1]["history_tokens_before"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["overflow", "deferred"])
async def test_jiuwen_history_summary_sends_saved_native_pairs(saved_profile, mode, monkeypatch):
    from test_context_message_format import records

    sender, runtime, model, state = setup_core("jiuwen", saved_profile, (1, 1))
    prior_summary, prior_turn = old_items()
    history = prior_turn.content.copy()
    history["execution_records"] = records(count=1)
    prior_turn = ContextItem.from_input(ContextItemInput(id="old-turn", type="conversation_turn", content=history))
    runtime.run_context = runtime.context_manager.prepare_items_context("", [prior_summary, prior_turn])
    if mode == "deferred":
        runtime.context_manager.config.pending_history_summary_message_id = 4
    else:
        model.context_recovery = runtime
        original = sender.invoke

        def reject_first(request, **kwargs):
            if not sender.bodies:
                sender.bodies.append(json.loads(request.body_bytes))
                raise ModelTransportError("HTTP_STATUS_ERROR", response=RawHttpResponse(
                    400, {}, b'{"error":{"code":"context_length_exceeded"}}',
                ))
            return original(request, **kwargs)

        monkeypatch.setattr(sender, "invoke", reject_first)

    answer = await model.invoke([{"role": "user", "content": state.query}])

    assert answer.content == "VISIBLE_ACCEPTED_OUTPUT"
    assert sender.summary_count == 1
    summary = next(body for body in sender.bodies if "Conversation content to summarize:" in json.dumps(body))
    assert "CURRENT_TASK" not in json.dumps(summary)
    assert "result-0" not in summary["messages"][-1]["content"]
    calls = [call for message in summary["messages"] for call in message.get("tool_calls", ())]
    observations = [message for message in summary["messages"] if message["role"] == "tool"]
    assert len(calls) == 1 and calls[0]["id"] == "step-a-call-0"
    assert observations == [{"role": "tool", "tool_call_id": "step-a-call-0", "content": "result-0"}]
    assert all(key not in summary for key in ("tools", "tool_choice", "parallel_tool_calls"))
    final = json.dumps(sender.bodies[-1])
    assert "LOCAL_COMPACT_VIEW" in final and "CURRENT_TASK" in final
