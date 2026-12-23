# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Regression coverage for history replay at the native model boundary."""

from contextlib import asynccontextmanager
from copy import deepcopy
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from nexent.core.agents.contracts.config import AgentConfig, ModelConfig
from nexent.core.agents.contracts.run import AgentHistory, AgentRunInfo
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter, _prepend_context_messages
from nexent.core.agents.cores.jiuwen.tool_results import ToolResultRail
from nexent.core.concurrency.cancellation import RunCancellationScope
from nexent.core.model_service.contracts import AssistantMessage as ServiceMessage
from nexent.core.model_service.contracts import ModelEvent
from nexent.core.utils.observer import MessageObserver
from openjiuwen.core.foundation.llm.model_clients.base_model_client import (
    BaseModelClient,
)
from openjiuwen.core.foundation.llm.schema.message import (
    AssistantMessage,
    SystemMessage,
    ToolMessage,
    UserMessage,
)
from test_jiuwen_model_service import saved_profile as _saved_profile

saved_profile = _saved_profile


def adapter_with_history(history, profile):
    info = AgentRunInfo(
        query="Current question", observer=MessageObserver(lang="en"), stop_event=Event(),
        agent_config=AgentConfig(name="history", description="History fixture", model_name="fixture", tools=[]),
        tenant_id="tenant",
        model_config_list=[ModelConfig(cite_name="fixture", model_name=profile.identity.request_model_id,
                                      url=profile.connection.base_url, resolved_profile=profile)],
        history=history,
    )
    adapter = JiuwenAdapter(info)
    adapter.validate()
    adapter.scope = RunCancellationScope(info.stop_event)
    adapter._compile_context()
    return adapter


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("dictionary_input", [False, True])
async def test_history_reaches_native_model_in_order(monkeypatch, streaming, dictionary_input, saved_profile):
    adapter = adapter_with_history([
        AgentHistory(role="user", content="Remember blue"),
        AgentHistory(role="assistant", content="I remember blue"),
    ], saved_profile)
    captured = []

    result = ServiceMessage(content_parts=[{"type": "text", "text": "answer"}], finish_reason="stop")

    def capture(request):
        roles = {"application_instruction": "system", "user_input": "user", "assistant_history": "assistant"}
        captured.extend({"role": roles[item.semantic_role], "content": item.content_parts[0]["text"]}
                        for item in request.messages)

    async def invoke(request, profile, **kwargs):
        capture(request)
        return result

    @asynccontextmanager
    async def stream(request, profile, **kwargs):
        capture(request)
        async def events():
            yield ModelEvent(request_id=request.request_id, message_id=result.message_id, sequence=1,
                             type="message_completed", message=result, finish_reason="stop")
        yield events()

    adapter.run_info.model_service = SimpleNamespace(ainvoke=invoke, astream=stream)
    messages = [SystemMessage(content="Business instructions"), UserMessage(content="Current question")]
    if dictionary_input:
        messages = [message.model_dump() for message in messages]
    model = adapter._create_model()
    if streaming:
        assert "".join([chunk.content async for chunk in model.stream(messages)]) == "answer"
    else:
        assert (await model.invoke(messages)).content == "answer"
    assert [(message["role"], message["content"]) for message in captured] == [
        ("system", "Business instructions"), ("user", "Remember blue"),
        ("assistant", "I remember blue"), ("user", "Current question"),
    ]
    assert len(messages) == 2


async def test_empty_history_keeps_native_input(monkeypatch, saved_profile):
    adapter = adapter_with_history([], saved_profile)
    messages = [SystemMessage(content="Instructions"), UserMessage(content="New question")]

    async def invoke(request, profile, **kwargs):
        assert [item.content_parts[0]["text"] for item in request.messages] == ["Instructions", "New question"]
        raise RuntimeError("Provider unavailable")

    adapter.run_info.model_service = SimpleNamespace(ainvoke=invoke)
    with pytest.raises(RuntimeError, match="Provider unavailable"):
        await adapter._create_model().invoke(messages)


@pytest.mark.parametrize("dictionary_input", [False, True])
def test_history_preserves_native_tool_calls_and_structured_content(dictionary_input):
    assistant = AssistantMessage(content="", tool_calls=[
        {"id": "call-1", "type": "function", "function": {"name": "add", "arguments": '{"a": 2}'}}
    ], reasoning_content="Tool reasoning")
    tool = ToolMessage(content="2", tool_call_id="call-1")
    prefix = [{"role": "user", "content": [{"type": "text", "text": "Earlier question"}]}]
    messages = [SystemMessage(content="Instructions"), assistant, tool]
    if dictionary_input:
        messages = [message.model_dump() for message in messages]
    original = deepcopy(messages)
    actual = _prepend_context_messages(messages, prefix)
    serialized = BaseModelClient._convert_messages_to_dict(actual)
    assert serialized[1]["content"] == prefix[0]["content"]
    assert serialized[2]["tool_calls"][0]["id"] == "call-1"
    assert serialized[2]["reasoning_content"] == "Tool reasoning"
    assert serialized[3]["tool_call_id"] == "call-1"
    assert messages == original
    if not dictionary_input:
        assert actual[2] is assistant and actual[3] is tool


async def test_native_prompt_and_retry_configuration(monkeypatch, saved_profile):
    from openjiuwen.harness.rails import model_anomaly_detection_rail

    from nexent.core.agents.cores.jiuwen import adapter as jiuwen, native_dependencies

    adapter = adapter_with_history([AgentHistory(role="user", content="Analyze an old image")], saved_profile)
    adapter.run_info.thread_manager = SimpleNamespace()
    monkeypatch.setattr(adapter, "_skill_rails", list)
    bind_executor = Mock()
    monkeypatch.setattr(adapter, "_bind_text_executor", bind_executor)
    monkeypatch.setattr(jiuwen, "AgentResources", lambda **kwargs: SimpleNamespace(
        _prepare_file_workspace=lambda query: query,
        _run_sandbox_session=lambda info: None,
        _bind_sandbox_skill_scripts=Mock(),
    ))
    factory = Mock()
    retry_factory = Mock()
    monkeypatch.setattr(native_dependencies, "create_collaboration_host", factory)
    monkeypatch.setattr(model_anomaly_detection_rail, "ModelAnomalyDetectionRail", retry_factory)
    adapter.prepare()
    bind_executor.assert_called_once_with()
    options = factory.call_args.kwargs
    assert "only the latest user request" in options["system_prompt"]
    assert "not pending tasks" in options["system_prompt"]
    assert "Do not repeat earlier requests or tool calls" in options["system_prompt"]
    assert options["enable_model_anomaly_detection_rail"] is False
    assert options["enable_tool_resilience_rail"] is False
    assert options["enable_skill_discovery"] is False
    assert [type(rail) for rail in options["rails"]] == [ToolResultRail]
    assert options["parallel_tool_calls"] is True
    assert "standard Markdown syntax" in options["system_prompt"]
    assert "<final_answer>" not in options["system_prompt"]
    parallel_guidance = "Run direct Python in its own step"
    assert parallel_guidance not in options["system_prompt"]
    retry_factory.assert_not_called()

    prepare_messages = AsyncMock(side_effect=lambda messages, tools: messages)
    adapter.context_bridge = SimpleNamespace(prepare_messages=prepare_messages)
    messages = [SystemMessage(content=options["system_prompt"]), UserMessage(content="Current question")]
    assert await adapter._prepare_model_messages(messages, []) is messages

    adapter._parallel_prompt_tools.add("search")
    tools = [{"name": "search"}]
    prepared = await adapter._prepare_model_messages(messages, tools)
    assert [message.role for message in prepared] == ["system", "system", "user"]
    assert prepared[0] is messages[0] and prepared[-1] is messages[-1]
    assert parallel_guidance in prepared[1].content
    prepare_messages.assert_awaited_with(prepared, tools)


@pytest.mark.parametrize("read_only", [False, True])
async def test_jiuwen_parallel_skill_instructions_follow_the_run_permissions(saved_profile, read_only):
    from nexent.core.prompts import load_prompt, render_prompt_text

    adapter = adapter_with_history([], saved_profile)
    adapter.run_info.observer.lang = "zh"
    adapter.run_info.parallel_child_mode = "read_only" if read_only else None
    prepare = AsyncMock(side_effect=lambda messages, tools: messages)
    adapter.context_bridge = SimpleNamespace(prepare_messages=prepare)
    adapter._parallel_skill_name = "run_skill_script"
    adapter._parallel_prompt_tools.add("run_skill_script")
    policy = load_prompt("zh", "cores/jiuwen/chat")
    initial = adapter._compile_context()
    messages = [SystemMessage(content=initial), UserMessage(content="Use the available scripts")]
    tools = [{"name": "read_skill_md" if read_only else "run_skill_script"}]

    prepared = await adapter._prepare_model_messages(messages, tools)

    if read_only:
        assert policy["read_only"] in initial
        assert prepared is messages
    else:
        assert policy["native"] in initial
        skill_guidance = render_prompt_text(policy["parallel_skill"], {"tool_name": "run_skill_script"})
        assert prepared[1].role == "system"
        assert policy["parallel"] in prepared[1].content
        assert skill_guidance in prepared[1].content
    prepare.assert_awaited_once_with(prepared, tools)
