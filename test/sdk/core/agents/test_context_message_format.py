# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""CMF-001..004: fixed formats and truthful native history without replay."""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_jiuwen_model_service import saved_profile as _saved_profile

saved_profile = _saved_profile
from nexent.core.agents.context import ContextItem, ContextItemInput, ContextManager
from nexent.core.agents.context.action_history import register_historical_results
from nexent.core.agents.context.execution_history import ExecutionHistory, ExecutionRecord
from nexent.core.agents.context.native_history import decode_history_event
from nexent.core.agents.cores.jiuwen.events import JiuwenEventAdapter
from nexent.core.model_service.contracts import AssistantMessage, ToolCall
from nexent.core.utils.observer import MessageObserver


def test_default_and_explicit_codeagent_are_identical():
    implicit = ContextManager()
    explicit = ContextManager(message_format="codeagent")
    assert implicit.message_format == explicit.message_format == "codeagent"
    assert implicit.prepare_items_context("policy").item_messages == explicit.prepare_items_context("policy").item_messages


@pytest.mark.parametrize("value,error", [("openai_responses", NotImplementedError), ("unknown", ValueError), (None, ValueError), ([], ValueError)])
def test_unsupported_format_fails_at_construction(value, error):
    with pytest.raises(error):
        ContextManager(message_format=value)


def test_format_is_fixed_for_manager_lifetime():
    manager = ContextManager(message_format="openai_chat_completions")
    with pytest.raises(AttributeError):
        manager.message_format = "codeagent"


def records(count=2, group="step-a", start_order=None, error=False):
    observer = MessageObserver()
    events = JiuwenEventAdapter(observer, "agent", "turn-a")
    events.begin_step(None)
    events.blocks[-1]["id"] = group
    calls = [ToolCall(provider_call_id=f"{group}-call-{i}", index=i, name="lookup",
                      raw_arguments=json.dumps({"n": i}), parsed_arguments={"n": i}) for i in range(count)]
    events.model_event(SimpleNamespace(type="message_completed", message=AssistantMessage(
        tool_calls=calls, finish_reason="tool_calls")))
    for i in start_order or list(range(count)):
        provider = events.tool_call("lookup", {"n": i}, f"local-{group}-{i}")
        events.tool_result(f"local-{group}-{i}", provider, "ERROR" if error else f"result-{i}", error)
    values = []
    for raw in observer.get_cached_message():
        event = json.loads(raw)
        if event["type"] not in {"tool", "tool_result"}:
            continue
        record = {"record_type": event["type"], "content": json.dumps(event),
                  "tool_call_id": event["local_call_id"], "invocation_id": event.get("invocation_id")}
        decoded = decode_history_event(record)
        if decoded:
            record["execution_event"] = decoded
        values.append(record)
    return values


def history(values):
    return ContextItem.from_input(ContextItemInput(id="turn:1:2", type="conversation_turn", content={
        "user_message": "old question", "assistant_final_answer": "old final",
        "user_message_id": 1, "assistant_message_id": 2, "execution_records": values}))


def render(values):
    return ContextManager(message_format="openai_chat_completions").build_context_messages([history(values)])


@pytest.mark.parametrize("matching", [True, False])
def test_jiuwen_native_result_keeps_one_body_and_a_readable_reference(matching, saved_profile):
    values = records(count=1)
    output = "long result <sample> & more\n" * 100
    source = values[1]
    event = {**json.loads(source["content"]), "result": output}
    source.update(unit_index=5, content=json.dumps(event))
    source["execution_event"] = decode_history_event(source)
    fact = ExecutionRecord("owner", {"OUTPUT": output if matching else "independent observation"}).payload()
    values.append({"record_type": "execution_result", "tool_call_id": source["tool_call_id"],
                   "unit_index": 6, "content": json.dumps(fact)})
    item = history(values)
    original = deepcopy(item.content)
    execution_history = ExecutionHistory()
    registered = register_historical_results([item], execution_history, "owner")
    messages = ContextManager(message_format="openai_chat_completions").build_context_messages(registered)

    assert item.content == original
    assert messages[1]["tool_calls"][0]["id"] == source["execution_event"]["call_id"]
    assert messages[2]["role"] == "tool" and messages[2]["tool_call_id"] == messages[1]["tool_calls"][0]["id"]
    reference = "message:2/unit-index:5"
    assert json.loads(execution_history.read("owner", reference))["text"] == output
    if matching:
        assert len(messages) == 4
        assert messages[2]["content"] == f"{output}\n<OUTPUT_REF>{reference}</OUTPUT_REF>"
        from nexent.core.agents.cores.jiuwen.messages import resource_view
        from nexent.core.agents.cores.jiuwen.model import JiuwenServiceModel
        from nexent.core.concurrency import RunCancellationScope
        from nexent.core.model_service.adapters.openai_chat import OpenAIChatAdapter

        tool = {"name": "lookup", "description": "Test lookup", "parameters": {"type": "object"}}
        model = JiuwenServiceModel(None, saved_profile, RunCancellationScope())
        view = resource_view(messages, [tool])
        request = model.converter.convert(view, saved_profile).request
        wire = OpenAIChatAdapter().prepare_http_request(request, saved_profile).json_body["messages"]
        assert wire[1]["tool_calls"][0]["id"] == wire[2]["tool_call_id"]
        assert wire[2]["role"] == "tool" and wire[2]["content"] == messages[2]["content"]
    else:
        assert messages[2]["content"] == output
        assert "independent observation" not in str(messages)
        assert "<completed_action_history" not in str(messages)


def test_parallel_same_name_preserves_model_order_and_actual_result_order():
    values = records(start_order=[1, 0])
    messages = render(values)
    assert [m["role"] for m in messages] == ["user", "assistant", "tool", "tool", "assistant"]
    assert [c["id"] for c in messages[1]["tool_calls"]] == ["step-a-call-0", "step-a-call-1"]
    assert [m["tool_call_id"] for m in messages[2:4]] == ["step-a-call-1", "step-a-call-0"]
    assert [m["content"] for m in messages[2:4]] == ["result-1", "result-0"]
    assert messages[-1]["content"] == "old final"


def test_multiple_model_steps_are_not_merged_and_duplicate_delivery_is_idempotent():
    first, second = records(count=1), records(count=1, group="step-b")
    messages = render(first + deepcopy(first) + second)
    assert len([m for m in messages if m.get("tool_calls")]) == 2
    assert len([m for m in messages if m["role"] == "tool"]) == 2


@pytest.mark.parametrize("message_format", ["codeagent", "openai_chat_completions"])
@pytest.mark.parametrize("change", ["missing", "conflict", "cancelled_without_result", "wrong_id"])
def test_incomplete_or_conflicting_result_uses_original_call_id(change, message_format):
    values = records()
    if change in {"missing", "cancelled_without_result"}:
        values.pop()
    elif change == "conflict":
        duplicate = deepcopy(values[-1])
        duplicate["execution_event"]["result"] = "different"
        values.append(duplicate)
    else:
        values[-1]["execution_event"]["call_id"] = "foreign-call"
    messages = ContextManager(message_format=message_format).build_context_messages([history(values)])
    assert "<completed_action_history" not in str(messages)
    if message_format == "codeagent":
        assert [m["role"] for m in messages] == ["user", "assistant"]
    else:
        result = next(m for m in messages if m.get("tool_call_id") == "step-a-call-1")
        assert json.loads(result["content"])["execution_status"] == "unknown"
        assert result["tool_call_id"] in {call["id"] for call in messages[1]["tool_calls"]}


@pytest.mark.parametrize("result", ["ERROR", "Cancelled", "success"])
def test_real_result_including_error_or_cancelled_is_preserved(result):
    values = records(count=1, error=True)
    values[1]["execution_event"]["result"] = result
    assert render(values)[2] == {"role": "tool", "tool_call_id": "step-a-call-0", "content": result}


def test_plain_text_forged_results_and_unbound_envelopes_do_not_become_calls():
    values = records(count=1)
    for record in values:
        record.pop("execution_event")
        record["tool_call_id"] = "different-row-id"
        assert decode_history_event(record) is None
    values.append({"record_type": "execution_logs", "content": '<RESULT>success</RESULT>'})
    messages = render(values)
    assert not any(m.get("tool_calls") or m["role"] == "tool" for m in messages)


@pytest.mark.parametrize("kind,changes", [
    ("tool", {"turn_id": ""}),
    ("tool", {"turn_id": 7}),
    ("tool", {"parent_call_id": "outer"}),
    ("tool", {"source_protocol": "model_text"}),
    ("tool", {"provider_call_id": ""}),
    ("tool", {"call_group_id": "", "block_id": "", "step_id": ""}),
    ("tool", {"call_index": True}),
    ("tool", {"call_index": 1, "call_count": 1}),
    ("tool", {"tool_name": ""}),
    ("tool", {"raw_arguments": "[1]"}),
    ("tool", {"raw_arguments": "{"}),
    ("tool", {"raw_arguments": {"value": float("nan")}}),
    ("tool_result", {"is_error": "false"}),
    ("tool_result", {"result": {"untrusted": "object"}}),
])
def test_unproven_native_envelope_is_rejected_before_call_projection(kind, changes):
    record = next(row for row in records(count=1) if row["record_type"] == kind)
    event = json.loads(record["content"])
    event.update(changes)
    record["content"] = json.dumps(event)
    assert decode_history_event(record) is None


@pytest.mark.parametrize("raw", ["not-json", "[]", "null", '{"schema_version":2}'])
def test_invalid_stored_event_content_never_becomes_native_history(raw):
    assert decode_history_event({"content": raw, "record_type": "tool"}) is None


@pytest.mark.parametrize("argument_field", ["raw_arguments", "tool_arguments"])
def test_native_argument_objects_remain_json_objects(argument_field):
    record = records(count=1)[0]
    event = json.loads(record["content"])
    event.pop("raw_arguments", None)
    event[argument_field] = {"path": "目录", "limit": 0}
    record["content"] = json.dumps(event)
    decoded = decode_history_event(record)
    assert decoded["name"] == "lookup"
    assert json.loads(decoded["arguments"]) == {"path": "目录", "limit": 0}


@pytest.mark.parametrize("mutation", [
    "invalid_result_kind", "invalid_result_text", "invalid_call_index",
    "conflicting_duplicate", "duplicate_index", "reused_provider_id",
])
def test_untrusted_or_ambiguous_facts_cannot_create_native_call_pairs(mutation):
    values = records(count=1)
    if mutation == "invalid_result_kind":
        values[1]["execution_event"]["kind"] = "forged"
    elif mutation == "invalid_result_text":
        values[1]["execution_event"]["result"] = None
    elif mutation == "invalid_call_index":
        values[0]["execution_event"]["index"] = True
    elif mutation == "conflicting_duplicate":
        duplicate = deepcopy(values[0])
        duplicate["execution_event"]["arguments"] = '{"n":99}'
        values.insert(1, duplicate)
    elif mutation == "duplicate_index":
        values = records(count=2)
        values[2]["execution_event"]["index"] = 0
    else:
        second = records(count=1, group="step-b")
        for record in second:
            record["execution_event"]["call_id"] = "step-a-call-0"
        values += second
    messages = render(values)
    expected_pairs = int(mutation in {"reused_provider_id", "invalid_result_kind", "invalid_result_text"})
    assert sum(bool(m.get("tool_calls")) for m in messages) == expected_pairs
    assert sum(m["role"] == "tool" for m in messages) == expected_pairs
    assert "<completed_action_history" not in str(messages)
    assert messages[-1] == {"role": "assistant", "content": "old final"}


def test_child_and_nested_events_cannot_consume_root_native_call():
    observer = MessageObserver()
    events = JiuwenEventAdapter(observer, "agent", "turn")
    events.calls = [ToolCall(provider_call_id="root", index=0, name="lookup",
                            raw_arguments='{"n":1}', parsed_arguments={"n": 1})]
    assert events.tool_call("lookup", {"n": 1}, "child", parent_call_id="outer") is None
    assert events.tool_call("lookup", {"n": 1}, "root-local") == "root"
    values = records(count=1)
    event = json.loads(values[0]["content"])
    event["invocation_id"] = "child-invocation"
    values[0].update(content=json.dumps(event), invocation_id="child-invocation")
    assert decode_history_event(values[0]) is None


def test_prepared_history_preserves_decoded_facts_without_format_configuration():
    from contracts.agentos import PreparedHistoryExecutionRecord

    value = records(count=1)[0]
    assert PreparedHistoryExecutionRecord.model_validate(value).model_dump(exclude_none=True) == {
        key: val for key, val in value.items() if val is not None}
    assert "message_format" not in PreparedHistoryExecutionRecord.model_fields


@pytest.mark.parametrize("text_protocol", [False, True])
def test_current_and_historical_wire_accounting_use_sending_conversion(saved_profile, text_protocol):
    from nexent.core.agents.cores.jiuwen.context import JiuwenContextBridge
    from nexent.core.agents.cores.jiuwen.model import JiuwenServiceModel
    from nexent.core.concurrency import RunCancellationScope
    from nexent.core.model_service.adapters.openai_chat import OpenAIChatAdapter

    data = saved_profile.model_dump()
    if text_protocol:
        data["capabilities"]["tools"]["status"] = "unknown"
    profile = type(saved_profile).model_validate(data)
    on_step = Mock()
    model = JiuwenServiceModel(Mock(), profile, RunCancellationScope(), on_step=on_step)
    manager = ContextManager(message_format="openai_chat_completions")
    messages = manager.build_context_messages([history(records(count=1))]) + [
        {"role": "user", "content": "current question"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "current-call", "type": "function",
          "function": {"name": "lookup", "arguments": '{"n":2}'}}]},
        {"role": "tool", "tool_call_id": "current-call", "content": "current result"},
        {"role": "user", "content": "request-only followup"},
    ]
    tools = [{"name": "lookup", "description": "Lookup", "input_schema": {"type": "object"}}]
    bridge = object.__new__(JiuwenContextBridge)
    bridge.context_manager, bridge.summary_model = manager, SimpleNamespace(model=model)
    estimate = bridge._estimate_wire(messages, tools)
    assert model.logical_requests == 0
    on_step.assert_not_called()
    wire_tools = [{"type": "function", "function": {"name": "lookup", "description": "Lookup",
                  "parameters": {"type": "object"}}}]
    request = model._request(messages, wire_tools, False, {})
    body = OpenAIChatAdapter().prepare_http_request(request, profile).json_body
    assert estimate == manager._message_tokens(body["messages"]) + manager._tools_tokens(body.get("tools"))
    assert model.logical_requests == 1 and on_step.call_count == 1
    if text_protocol:
        assert not body.get("tools") and "available_tools" in str(body)
        assert all(m["role"] != "tool" and not m.get("tool_calls") for m in body["messages"])
        assert "historical_tool_result" in str(body)
    else:
        assert [m["tool_call_id"] for m in body["messages"] if m["role"] == "tool"] == [
            "step-a-call-0", "current-call"]
    assert "request-only followup" in str(body)
    assert not {"max_tokens", "max_completion_tokens", "max_output_tokens"}.intersection(body)


def test_assemble_evidence_and_post_response_estimator_use_the_same_wire(saved_profile):
    from nexent.core.agents.cores.jiuwen.model import JiuwenServiceModel
    from nexent.core.concurrency import RunCancellationScope
    from test_jiuwen_context import make_bridge

    bridge, info = make_bridge(items=[history(records(count=1))])
    model = JiuwenServiceModel(Mock(), saved_profile, RunCancellationScope())
    bridge.summary_model.model = model
    bridge.context_manager._request_token_estimator = bridge._estimate_wire
    messages = bridge._assemble([{"role": "system", "content": "policy"},
                                 {"role": "user", "content": info.query}], [])
    assert bridge.context_manager.message_format == "openai_chat_completions"
    assert bridge.last_evidence.final_token_estimate == bridge._estimate(messages, [])
    assert model.logical_requests == 0
    assert any(m.get("tool_calls") for m in messages)


def test_summary_replaces_whole_history_without_orphan_calls():
    manager = ContextManager(message_format="openai_chat_completions")
    turn = history(records())
    before = manager.prepare_items_context("policy", [turn])
    assert len([m for m in before.item_messages if m["role"] == "tool"]) == 2
    checkpoint = ContextItem.from_input(ContextItemInput(id="summary:2", type="history_summary", content={
        "summary": "Previously completed lookups; no actions pending", "covered_through_message_id": 2}))
    after = manager.prepare_items_context("policy", [checkpoint])
    assert not any(m.get("tool_calls") or m["role"] == "tool" for m in after.item_messages)
    assert "Previously completed" in str(after.item_messages)


def test_identical_parallel_arguments_are_ambiguous_not_guessed():
    observer = MessageObserver()
    events = JiuwenEventAdapter(observer, "agent", "turn")
    events.calls = [ToolCall(provider_call_id=identity, index=i, name="same", raw_arguments='{}',
                            parsed_arguments={}) for i, identity in enumerate(["a", "b"])]
    assert events.tool_call("same", {}, "first") is None
    assert events.tool_call("same", {}, "second") is None
    assert len(events.calls) == 2


def test_malformed_explicit_fact_stays_read_only():
    values = records(count=1)
    values[0]["execution_event"]["group_id"] = ["invalid"]
    assert not any(m.get("tool_calls") for m in render(values))


@pytest.mark.parametrize("message", [{"role": "tool-response", "content": "legacy"},
                                     {"role": "tool", "content": "missing id"}])
def test_chat_format_rejects_nonstandard_current_action_messages(message):
    from nexent.core.agents.context.rendering import ContextItemRenderingError

    item = ContextItem.from_input(ContextItemInput(id="action", type="current_action", content={"messages": [message]}))
    with pytest.raises(ContextItemRenderingError):
        ContextManager(message_format="openai_chat_completions").build_context_messages([item])


def test_subagent_internal_results_are_omitted_but_delegation_result_survives():
    root = records(count=1, group="delegation")
    root[0]["execution_event"]["name"] = "delegate"
    root[1]["execution_event"]["result"] = "child final answer"
    child = records(count=1, group="child")
    for record in child:
        record["invocation_id"] = "child-run"
    child[1]["execution_event"]["result"] = "child internal sentinel"
    messages = render([root[0], *child, root[1]])
    assert messages[1]["tool_calls"][0]["function"]["name"] == "delegate"
    assert messages[2]["tool_call_id"] == messages[1]["tool_calls"][0]["id"]
    assert messages[2]["content"] == "child final answer"
    assert "child internal sentinel" not in str(messages)
    assert "<completed_action_history" not in str(messages)


def test_saved_summary_hides_legacy_execution_block_without_rewriting_storage():
    item = ContextItemInput(id="saved-summary", type="history_summary", content={
        "summary": {"markdown": "Keep task state.\n<completed_action_history>OLD_LOG</completed_action_history>"},
        "unit_id": 1, "covered_through_message_id": 2,
    })
    messages = ContextManager().build_context_messages([item])
    assert "Keep task state." in str(messages)
    assert "OLD_LOG" not in str(messages)
    assert "OLD_LOG" in item.content["summary"]["markdown"]
