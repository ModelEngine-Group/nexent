# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Overflow recovery preserves source data and only adopts accepted replacements."""

from threading import Event
from types import SimpleNamespace

import pytest
from test_run_local_completion import old_items

from nexent.core.agents.context import ContextManager, ContextManagerConfig
from nexent.core.agents.context.execution_history import ExecutionHistory
from nexent.core.agents.context.llm_summary import SummaryResult
from nexent.core.agents.context.maintenance import compact_deferred_history, summarize_history
from nexent.core.agents.context.models import CurrentActionContextItem
from nexent.core.agents.context.request_recovery import AgentRequestRecovery
from nexent.core.model_service.contracts import (
    AgentCompletionInput,
    AssistantMessage,
    ModelError,
    ModelMessage,
    ModelRequest,
    ToolCall,
    ToolDefinition,
)
from nexent.core.model_service.service import ModelServiceError


REQUEST_ID = "agent-overflow"
OVERFLOW = ModelError(category="MODEL_CONTEXT_EXCEEDED", scope="provider",
                      retryable=False, safe_message="Context limit reached", request_id=REQUEST_ID)
CURRENT = ModelMessage(semantic_role="user", content_parts=[{"type": "text", "text": "Current task"}])
READER = ToolDefinition(name="read_execution_output", description="Read an original result", input_schema={})


@pytest.fixture
def context_setup():
    events = []
    manager = ContextManager(ContextManagerConfig(
        policy_layers={"agent": {"processing_mode": "adaptive_compact"}},
        defer_completed_turn_compaction=True,
        pending_history_summary_message_id=4,
        history_summary_status_sink=events.append,
    ))
    return manager, events


def make_request(messages, *, reader=False):
    return ModelRequest(request_id=REQUEST_ID, config_revision=1, outlet_id=None,
                        messages=messages, tools=[READER] if reader else [])


def convert_history(messages):
    return [ModelMessage(semantic_role=message["role"],
                         content_parts=[{"type": "text", "text": message["content"]}]) for message in messages]


def completion(recovery, request_id=REQUEST_ID):
    message = AssistantMessage(finish_reason="stop")
    message._agent_input = AgentCompletionInput(request_id, 2, "{}", recovery.boundary)
    return message


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("language", ["en", "zh"])
def test_recovery_shortens_a_referenced_result_without_destroying_it(context_setup, monkeypatch, native, language):
    manager, events = context_setup
    store = manager.config.execution_history = ExecutionHistory()
    output = "start " + "middle " * 650 + "end"
    key = store.register("owner", {"OUTPUT": output})
    store.bind(key, 4, 3)
    reference = store.get(key).reference
    model = SimpleNamespace(observer=SimpleNamespace(lang=language))
    call = ToolCall(index=0, name="lookup", provider_call_id="original-call", raw_arguments="{}")
    if native:
        result = ModelMessage(semantic_role="tool", tool_call_id=call.provider_call_id,
                              content_parts=[{"type": "text", "text": output}])
        sent = [ModelMessage(semantic_role="assistant", tool_calls=[call]), result]
    else:
        item = CurrentActionContextItem(id="action", type="current_action", content={
            "execution_key": key, "execution_fields": {"OUTPUT": output},
        })
        manager._selected_agent_executions = (item.model_dump_json(),)
        sent = convert_history(manager.build_context_messages([item]))
        assert output in str(sent[0].content_parts)

    def unexpected_summary(*_args, **_kwargs):
        pytest.fail("A readable reference is sufficient to recover this request")

    monkeypatch.setattr(manager._llm, "generate_summary", unexpected_summary)
    recovery = AgentRequestRecovery(manager, manager.agent_history_boundary(), model,
                                    cancelled=lambda: False, native_results={call.provider_call_id: key})
    request = make_request([*sent, CURRENT], reader=True)
    replacement = recovery.rebuild(request, OVERFLOW, convert_history)
    rendered = str([message.content_parts for message in replacement.messages])
    assert output not in rendered
    assert all(text in rendered for text in ("start", "end", reference, "execution output omitted"))
    if native:
        assert replacement.messages[0].tool_calls == [call]
        assert replacement.messages[1].tool_call_id == call.provider_call_id
    assert replacement.messages[-1] == CURRENT
    assert store.get(key).fields["OUTPUT"] == output
    assert "middle" in store.read("owner", reference, max_chars=100)
    assert not recovery.accept(completion(recovery, "unrelated"))
    assert recovery.accept(completion(recovery))
    assert [event["status"] for event in events] == ["compacting", "ready", "accepted"]
    assert events[-1]["summary"] == events[-2]["summary"]
    assert ("已缩短" if language == "zh" else "shortened") in events[-1]["summary"]["markdown"]
    assert manager._agent_history is None


@pytest.mark.parametrize("scenario", [
    "reader_missing", "unbound", "different_output", "short", "execution_absent", "missing_record",
])
def test_recovery_keeps_unreadable_or_unchanged_output(context_setup, scenario):
    manager, events = context_setup
    store = manager.config.execution_history = ExecutionHistory()
    output = "short" if scenario == "short" else "some result " * 400
    key = store.register("owner", {"OUTPUT": output})
    if scenario != "unbound":
        store.bind(key, 4, 3)
    if scenario == "execution_absent":
        item = CurrentActionContextItem(id="action", type="current_action",
                                        content={"execution_key": key, "execution_fields": {"OUTPUT": output}})
        manager._selected_agent_executions = (item.model_dump_json(),)
    lookup = "missing" if scenario == "missing_record" else key
    recovery = AgentRequestRecovery(manager, manager.agent_history_boundary(), None,
                                    cancelled=lambda: False, native_results={"linked": lookup})
    messages = [CURRENT]
    if scenario != "execution_absent":
        sent_output = "different" if scenario == "different_output" else output
        messages.insert(0, ModelMessage(semantic_role="tool", tool_call_id="linked",
                                        content_parts=[{"type": "text", "text": sent_output}]))
    request = make_request(messages, reader=scenario != "reader_missing")
    original = request.model_dump()
    with pytest.raises(ModelServiceError) as raised:
        recovery.rebuild(request, OVERFLOW, convert_history)
    assert raised.value.error == OVERFLOW
    assert request.model_dump() == original
    assert [event["status"] for event in events] == ["compacting", "idle"]
    assert not recovery.accept(completion(recovery))


@pytest.mark.parametrize("scenario", ["split", "empty", "cancel", "mismatch", "duplicate", "deadline"])
def test_recovery_summarizes_only_one_exact_history_span(context_setup, monkeypatch, scenario):
    manager, events = context_setup
    cancelled = Event()
    items = old_items()
    manager._selected_recovery_items = items
    old = convert_history(manager.build_context_messages(items))
    calls = []

    def generate(payload, _model, *, source_messages, **_kwargs):
        calls.append(source_messages)
        if scenario == "empty":
            return SummaryResult()
        if scenario == "cancel":
            cancelled.set()
        if scenario == "split" and len(calls) == 1:
            return SummaryResult(failure_category=OVERFLOW.category)
        return SummaryResult(summary_text="Recovered history")

    monkeypatch.setattr(manager._llm, "generate_summary", generate)
    recovery = AgentRequestRecovery(manager, manager.agent_history_boundary(), None,
                                    cancelled=cancelled.is_set, deadline=0 if scenario == "deadline" else None)
    messages = old if scenario != "mismatch" else []
    if scenario == "duplicate":
        messages = [*old, *convert_history(manager.build_context_messages(items))]
    request = make_request([*messages, CURRENT])
    if scenario == "split":
        rebuilt = recovery.rebuild(request, OVERFLOW, convert_history)
        assert len(calls) == 4
        assert "OLD_HISTORY_TASK" in str(calls[1])
        assert "OLD_HISTORY_ANSWER" in str(calls[2])
        assert calls[-1] == [{"role": "assistant", "content": "Recovered history"}] * 2
        assert len(rebuilt.messages) == 2 and rebuilt.messages[-1] == CURRENT
        assert "Recovered history" in rebuilt.messages[0].content_parts[0]["text"]
        assert not recovery.accept(completion(recovery, "unrelated"))
    else:
        with pytest.raises(ModelServiceError, match=OVERFLOW.category):
            recovery.rebuild(request, OVERFLOW, convert_history)
        assert [event["status"] for event in events] == ["compacting", "idle"]
        assert not recovery.accept(completion(recovery))
        assert len(calls) == int(scenario in {"empty", "cancel"})

    with pytest.raises(ModelServiceError, match=OVERFLOW.category):
        recovery.rebuild(request, OVERFLOW, convert_history)


@pytest.mark.parametrize("scenario", ["wrong_boundary", "disabled", "stopped", "empty", "failure", "cancelled"])
def test_deferred_compression_leaves_history_available_on_skip_or_failure(context_setup, monkeypatch, scenario):
    manager, events = context_setup
    stopped = Event()
    if scenario == "wrong_boundary":
        manager.config.pending_history_summary_message_id = 999
    if scenario == "disabled":
        manager = ContextManager(ContextManagerConfig(
            pending_history_summary_message_id=4, history_summary_status_sink=events.append,
        ))
        assert manager.processing_mode != "adaptive_compact"
    if scenario == "stopped":
        stopped.set()
    calls = []

    def summary(payload, _model, **_kwargs):
        calls.append(payload)
        if scenario == "failure":
            raise RuntimeError("controlled provider failure")
        if scenario == "cancelled":
            stopped.set()
        return SummaryResult(summary_text="new summary" if scenario == "cancelled" else None)

    monkeypatch.setattr(manager._llm, "generate_summary", summary)
    run = manager.prepare_items_context(fallback_system_prompt="Policy", items=old_items())
    compact_deferred_history(manager, run, SimpleNamespace(stop_event=stopped))
    assert manager._agent_history is None
    assert "OLD_HISTORY_TASK" in str(manager.build_context_messages(run.items))
    if scenario in {"empty", "failure", "cancelled"}:
        assert len(calls) == 1
        assert [event["status"] for event in events] == ["compacting", "idle"]
    else:
        assert calls == events == []


@pytest.mark.parametrize("valid_turn", [False, True])
def test_recovery_with_missing_persistence_ids_adopts_a_run_local_summary(context_setup, monkeypatch, valid_turn):
    manager, events = context_setup
    checkpoint, turn = old_items()
    checkpoint.content.pop("unit_id")
    if not valid_turn:
        turn.content.pop("assistant_message_id")
    manager._selected_recovery_items = [checkpoint, turn]
    recovery = AgentRequestRecovery(manager, manager.agent_history_boundary(), None, cancelled=lambda: False)
    monkeypatch.setattr(manager._llm, "generate_summary",
                        lambda *_args, **_kwargs: SummaryResult(summary_text="Older facts"))
    request = make_request([*convert_history(manager.build_context_messages([checkpoint, turn])), CURRENT])
    recovery.rebuild(request, OVERFLOW, convert_history)
    assert recovery.accept(completion(recovery))
    assert manager._agent_history.content == {"summary": {"markdown": "Older facts"}}
    assert events[-1]["status"] == "accepted"
    assert "covered_through_message_id" not in events[-1]


def test_native_summary_splits_at_completed_tool_boundary_and_merges_as_prose(context_setup, monkeypatch):
    manager, _ = context_setup
    assistant = {"role": "assistant", "tool_calls": [{"id": "lookup"}]}
    result = {"role": "tool", "tool_call_id": "lookup", "content": "matched result"}
    user = {"role": "user", "content": "Earlier request"}
    model = SimpleNamespace(supports_native_summary=True)
    calls = []

    def summarize(prompt, _model, *, source_messages=None, **_kwargs):
        calls.append((prompt, source_messages))
        if len(calls) == 1:
            return SummaryResult(failure_category=OVERFLOW.category)
        return SummaryResult(summary_text=f"summary {len(calls)}")

    monkeypatch.setattr(manager._llm, "generate_summary", summarize)
    source = [user, assistant, result]
    text, attempts = summarize_history(manager, source, model, lambda: False)
    assert (text, attempts) == ("summary 4", 4)
    assert calls[:3] == [("", source), ("", [user]), ("", [assistant, result])]
    assert calls[-1] == ("", [{"role": "assistant", "content": text} for text in ("summary 2", "summary 3")])


def test_codeagent_summary_splits_complete_steps_without_reformatting(context_setup, monkeypatch):
    manager, _ = context_setup
    user = {"role": "user", "content": "Earlier question"}
    code = {"role": "assistant", "content": "<code>search()</code>"}
    result = {"role": "tool-response", "content": "<RESULT>Verified result</RESULT>"}
    batches = []

    def generate(text, _model, *, source_messages, **_kwargs):
        assert text == ""
        batches.append(source_messages)
        if len(batches) == 1:
            return SummaryResult(failure_category="MODEL_CONTEXT_EXCEEDED")
        return SummaryResult(summary_text=f"piece {len(batches)}")

    monkeypatch.setattr(manager._llm, "generate_summary", generate)
    assert summarize_history(manager, [user, code, result], object(), lambda: False) == ("piece 4", 4)
    assert batches[:3] == [[user, code, result], [user], [code, result]]
    assert [message["content"] for message in batches[-1]] == ["piece 2", "piece 3"]
