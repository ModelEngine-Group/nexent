# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Adapter resource registration preserves ownership, authorization and sandbox policy."""

import asyncio
import json
from threading import Event
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, MagicMock, Mock

import pytest
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
from nexent.core.agents.cores.jiuwen.parallel import ResourceAccess
from nexent.core.concurrency import RunCancellationScope
from nexent.core.concurrency.cancellation import RunTerminated
from nexent.core.utils.observer import MessageObserver


@pytest.fixture
def adapter():
    info = AgentRunInfo(query="Latest task", tenant_id="tenant", user_id="user", stop_event=Event(),
        observer=MessageObserver(lang="zh"), model_config_list=[],
        agent_config=AgentConfig(name="fixture", description="Fixture", model_name="model", tools=[]))
    instance = JiuwenAdapter(info)
    instance.scope, instance.manager = RunCancellationScope(info.stop_event), Mock()
    instance.run_info.thread_manager = instance.manager
    instance.native_agent = SimpleNamespace(ability_manager=Mock())
    instance.resources = SimpleNamespace(agent=SimpleNamespace(python_executor=None), sandbox_config=info.sandbox_config,
        _sandbox_executors=[], _sandbox_skill_runners=[], workspace_mapping="mapping",
        _pull_file_workspace_from_sandbox=Mock())
    return instance


def test_system_conflict_never_publishes_python_or_script_resources(adapter, mocker, tmp_path):
    from nexent.core.agents.resources.provider import AgentResources
    from nexent.core.agents.sandbox import execution as sandbox

    config = sandbox.SandboxConfig(level=sandbox.SandboxLevel.DOCKER, scope=sandbox.SandboxScope.SYSTEM,
                                   failure_policy="local")
    pool = sandbox.SandboxPoolManager()
    mocker.patch.object(sandbox.SandboxPoolManager, "get_instance", return_value=pool)
    recover = mocker.patch.object(pool, "_recover_docker_container",
                                  side_effect=sandbox.SandboxBackendUnavailableError("workspace conflict"))
    build = mocker.patch.object(pool, "_build_executor")
    local = mocker.patch.object(sandbox, "_make_local_executor")
    resources = adapter.resources = AgentResources(
        adapter.run_info.observer, [], adapter.run_info.stop_event, workspace_path=str(tmp_path),
        sandbox_config=config, cancellation_scope=adapter.scope,
    )
    resources.agent = SimpleNamespace(python_executor=None)
    push = mocker.patch.object(resources, "_push_file_workspace_to_sandbox")
    recover.assert_not_called()
    with pytest.raises(sandbox.SandboxBackendUnavailableError, match="workspace conflict"):
        adapter._allocate_python_executor(config)
    with pytest.raises(sandbox.SandboxBackendUnavailableError, match="workspace conflict"):
        resources._get_sandbox_script_runner(None, False, True)
    assert recover.call_count == 2
    assert all(call.args[0].failure_policy == "error" for call in recover.call_args_list)
    assert resources.agent.python_executor is None and not resources._sandbox_executors
    assert resources._sandbox_script_environment is None and resources._sandbox_script_runner is None
    assert not pool._environment_leases and not pool._system_containers
    push.assert_not_called()
    build.assert_not_called()
    local.assert_not_called()


def capture_registration(adapter, mocker):
    from nexent.core.agents.cores.jiuwen import native_dependencies

    def local_function(card, fn):
        wrapper = Mock(wraps=fn)
        wrapper.card = card
        return wrapper

    mocker.patch("openjiuwen.core.foundation.tool.LocalFunction", side_effect=local_function)
    mocker.patch.object(native_dependencies, "LocalFunction", side_effect=local_function)
    handler = mocker.patch.object(adapter, "_business_handler", side_effect=lambda name, fn, **kwargs: fn)
    return handler


@pytest.mark.parametrize("text_protocol", [True, False])
@pytest.mark.parametrize("retriever", [False, True])
def test_prepare_registers_agent_cards_separately_from_tools(adapter, mocker, text_protocol, retriever):
    from nexent.core.agents.cores.jiuwen import native_dependencies
    from openjiuwen.core.single_agent import AgentCard

    child = AgentConfig(name="child", description="Child", model_name="child-model", tools=[])
    tools = [ToolConfig(name="lookup", class_name="Lookup", source="local"),
             ToolConfig(name="parallel_executor", class_name="ParallelExecutorTool", source="builtin"),
             ToolConfig(name="remote_lookup", class_name="RemoteLookup", source="mcp")]
    adapter.run_info.agent_config.tools = tools
    adapter.text_protocol = text_protocol
    adapter.run_info.agent_config.worker_agents = [child]
    adapter.tool_configs, adapter.visible_tool_names = tools, {"lookup", "child", "remote", "parallel_executor"}
    external = SimpleNamespace(invocation_name="remote", description="Remote", name="Remote", agent_id=9,
                               url="https://fixture.invalid/agent", protocol_type="JSONRPC",
                               to_a2a_agent_info=Mock(return_value="external-info"))
    adapter.external_agents = [external]
    local, worker = Mock(), Mock()
    documents = [{"id": "doc-1", "content": "evidence", "source": "source-1"}]
    if retriever:
        local = type("KnowledgeBaseSearchTool", (), {})()
        local.forward = Mock(return_value=documents)
    original_forward = getattr(local, "forward")
    monitoring = Mock()
    from contextlib import nullcontext
    monitoring.trace_retriever_call.side_effect = lambda *args, **kwargs: nullcontext()
    mocker.patch("nexent.core.agents.resources.monitoring.get_monitoring_manager", return_value=monitoring)
    for tool, name in [(local, "lookup"), (worker, "child")]:
        tool.name, tool.description, tool.inputs = name, name, {"task": {"type": "string"}}
    resources = Mock()
    resources.create_tool.return_value = local
    resources._create_subagent_definition.return_value = worker
    resources._prepare_file_workspace.return_value = "Authorized latest task"
    resources._wrap_subagent.side_effect = lambda definition, *args, **kwargs: definition
    resource_type = mocker.patch("nexent.core.agents.cores.jiuwen.adapter.AgentResources", return_value=resources)
    capture_registration(adapter, mocker)
    native = adapter.native_agent
    factory = mocker.patch.object(native_dependencies, "create_collaboration_host", return_value=native)
    context_type = mocker.patch("nexent.core.agents.cores.jiuwen.context.JiuwenContextBridge")
    model = SimpleNamespace()
    mocker.patch.object(adapter, "_create_model", return_value=model)
    mocker.patch.object(adapter, "_compile_context", return_value="shared instructions")
    mocker.patch.object(adapter, "_bind_skill_sandbox")
    mocker.patch.object(adapter, "_skill_rails", return_value=[])
    parallel = mocker.patch.object(adapter, "_bind_parallel_tool")
    executor = mocker.patch.object(adapter, "_bind_text_executor")
    from nexent.core.agents.context.execution_history import ExecutionHistory
    from nexent.core.agents.contracts.context import ContextItemInput
    reader = Mock(return_value="old original")
    discovery = Mock(return_value={"results": [{"output_ref": "message:10/unit-index:3"}],
                                   "next_offset": 1, "eof": True})
    history = adapter.run_info.observer.execution_history = ExecutionHistory(
        read_conversation_result=reader, discover_summary_sources=discovery)
    adapter.context_items = [ContextItemInput(id="summary", type="history_summary", content={
        "summary": "Older results summarized", "covered_through_message_id": 50,
    })]
    adapter.run_info.tool_call_timeout_seconds = 900
    adapter.prepare()
    assert adapter.execution_history is history
    assert "old original" in adapter.business_tools["read_execution_output"].forward("message:10/unit-index:3")
    reader.assert_called_once_with(10, 3)
    discovered = json.loads(adapter.business_tools["read_execution_output"].forward("summary"))
    assert discovered["results"][0]["output_ref"] == "message:10/unit-index:3"
    discovery.assert_called_once()
    resources.create_tool.assert_called_once_with(tools[0])
    if retriever:
        assert local._nexent_monitoring_wrapped is True
        assert local.forward(task="search") is documents
        original_forward.assert_called_once_with(task="search")
        monitoring.trace_retriever_call.assert_called_once()
        monitoring.set_retriever_output.assert_called_once_with(documents)
        monitoring.trace_tool_call.assert_not_called()
    else:
        assert local.forward is original_forward
        monitoring.trace_retriever_call.assert_not_called()
        monitoring.trace_tool_call.assert_not_called()
    resources._create_subagent_definition.assert_called_once_with(child, {}, scope_factory=ANY)
    assert set(adapter.business_tools) == {"lookup", "child", "remote", "read_execution_output"}
    assert adapter.query == "Authorized latest task" and resources.core_run_info is adapter.run_info
    assert resource_type.call_args.kwargs["tenant_id"] == "tenant"
    assert resource_type.call_args.kwargs["user_id"] == "user"
    settings = factory.call_args.kwargs
    assert settings["system_prompt"] == "shared instructions" and settings["language"] == "cn"
    assert {tool.card.name for tool in settings["tools"]} == {"lookup", "read_execution_output"}
    assert settings["tool_owner_id"] == adapter.owner_id
    from openjiuwen.core.single_agent.ability_manager import AbilityManager
    assert all(AbilityManager._resolve_call_timeout(tool.card) == 900 for tool in settings["tools"])
    for key in ("enable_task_loop", "enable_sys_operation", "enable_read_image_multimodal",
                "enable_model_anomaly_detection_rail", "enable_tool_resilience_rail", "enable_skill_discovery"):
        assert settings[key] is False
    assert settings["parallel_tool_calls"] is not text_protocol
    assert adapter._parallel_prompt_tools == (set() if text_protocol else {"remote"})
    assert not any(tool.card.parallel_safe for tool in settings["tools"])
    assert model.prefix == [] and model.prepare_messages == adapter._prepare_model_messages
    context_type.assert_called_once_with(adapter.run_info, adapter.scope, adapter.manager, model, adapter.context_items,
                                         message_format="openai_chat_completions")
    assert parallel.call_count == int(text_protocol)
    executor.assert_called_once()
    calls = native.ability_manager.add_collaborator.call_args_list
    assert [call.args[0].card.name for call in calls] == ["child", "remote"]
    for call in calls:
        delegate = call.args[0]
        assert isinstance(delegate.card, AgentCard) and delegate.card.input_params["additionalProperties"] is False
        assert delegate.card.id.startswith(adapter.owner_id)
        assert adapter.events.local_tool_schemas[delegate.card.name] == delegate.card.input_params
        assert delegate.parent_session == adapter.session_id
        assert call.kwargs == {"parallel_safe": not text_protocol and delegate.card.name == "remote"}
    card, terminal = native.ability_manager.add_ability.call_args.args
    assert card.name == adapter.clarification.name
    with pytest.raises(RuntimeError, match="escaped the model boundary"):
        terminal(questions=[])


def test_cancelled_prepare_does_not_allocate_resources(adapter, mocker):
    resources = mocker.patch("nexent.core.agents.cores.jiuwen.adapter.AgentResources")
    adapter.run_info.stop_event.set()
    with pytest.raises(RunTerminated):
        adapter.prepare()
    resources.assert_not_called()


def test_reopening_chat_without_schedule_tool_removes_saved_policy_but_preserves_history(adapter):
    from nexent.core.agents.contracts.context import ContextItemInput
    from nexent.core.agents.prompt.policies import automation_tool_policy_item

    legacy = automation_tool_policy_item("zh", "<final_answer>legacy</final_answer>")
    summary = ContextItemInput(id="summary", type="history_summary", content={
        "summary": "User requested a reminder", "covered_through_message_id": 42,
    })
    adapter.run_info.agent_config.context_items = [legacy, summary]

    prompt = adapter._compile_context()

    assert "<final_answer>" not in prompt
    assert "User requested a reminder" in str(adapter.prefix_messages)
    assert adapter.run_info.agent_config.context_items == [legacy, summary]


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("text_protocol", [False, True])
def test_prepare_uses_current_schedule_description_and_matching_protocol(adapter, mocker, language, text_protocol):
    from nexent.core.agents.cores.jiuwen import native_dependencies
    from nexent.core.prompts import load_prompt
    from nexent.core.tools.create_scheduled_task_tool import CreateScheduledTaskProposalTool

    tool = CreateScheduledTaskProposalTool(create_proposal=Mock(), observer=adapter.run_info.observer)
    legacy = "Wrap the reply in <final_answer>legacy</final_answer>."
    schedule = ToolConfig(name=tool.name, class_name=type(tool).__name__, source="builtin",
                          description=legacy, description_zh=legacy)
    lookup = ToolConfig(name="lookup", class_name="Lookup", source="local", description="Custom lookup")
    adapter.run_info.observer.lang = language
    adapter.text_protocol = text_protocol
    adapter.tool_configs = [schedule, lookup]
    adapter.visible_tool_names = {tool.name, lookup.name}
    resources = mocker.patch("nexent.core.agents.cores.jiuwen.adapter.AgentResources").return_value
    resources.create_tool.side_effect = [tool, SimpleNamespace(name="lookup", inputs={}, forward=Mock())]
    resources._prepare_file_workspace.return_value = "Latest task"
    capture_registration(adapter, mocker)
    factory_name = "create_deep_agent" if text_protocol else "create_collaboration_host"
    factory = mocker.patch.object(native_dependencies, factory_name, return_value=adapter.native_agent)
    mocker.patch("nexent.core.agents.cores.jiuwen.context.JiuwenContextBridge")
    mocker.patch.object(adapter, "_create_model", return_value=SimpleNamespace())
    mocker.patch.object(adapter, "_bind_skill_sandbox")
    mocker.patch.object(adapter, "_skill_rails", return_value=[])
    mocker.patch.object(adapter, "_bind_text_executor")

    adapter.prepare()

    settings = factory.call_args.kwargs
    descriptions = {entry.card.name: entry.card.description for entry in settings["tools"]}
    assert descriptions[tool.name] == (tool.description_zh if language == "zh" else tool.description)
    assert descriptions["lookup"] == "Custom lookup"
    prompt = settings["system_prompt"]
    examples = load_prompt(language, "cores/jiuwen/chat")
    assert examples["automation_proposal_text" if text_protocol else "automation_proposal_native"] in prompt
    assert examples["automation_proposal_native" if text_protocol else "automation_proposal_text"] not in prompt
    assert "<final_answer>" not in prompt


@pytest.mark.parametrize(("configured_name", "enabled"), [(None, True), ("render_skill", True), (None, False)])
def test_prepare_registers_tool_result_rail(adapter, mocker, configured_name, enabled):
    from nexent.core.agents.cores.jiuwen import native_dependencies
    from nexent.core.agents.cores.jiuwen.tool_results import ToolResultRail

    name = configured_name or "run_skill_script"
    config = ToolConfig(name=configured_name, class_name="RunSkillScriptTool", source="builtin")
    adapter.tool_configs = [config] if enabled else []
    adapter.visible_tool_names = {name} if enabled else set()
    adapter.context_items = []
    tool = Mock()
    tool.name, tool.description, tool.inputs = name, "Run a Skill script", {}
    resources = mocker.patch("nexent.core.agents.cores.jiuwen.adapter.AgentResources").return_value
    resources.create_tool.return_value = tool
    resources._prepare_file_workspace.return_value = "Latest task"
    capture_registration(adapter, mocker)
    factory = mocker.patch.object(native_dependencies, "create_collaboration_host", return_value=adapter.native_agent)
    mocker.patch("nexent.core.agents.cores.jiuwen.context.JiuwenContextBridge")
    mocker.patch.object(adapter, "_create_model", return_value=SimpleNamespace())
    mocker.patch.object(adapter, "_compile_context", return_value="Instructions")
    mocker.patch.object(adapter, "_bind_skill_sandbox")
    mocker.patch.object(adapter, "_skill_rails", return_value=[])
    mocker.patch.object(adapter, "_bind_text_executor")

    adapter.prepare()

    settings = factory.call_args.kwargs
    assert [entry.card.name for entry in settings["tools"]] == ([name] if enabled else [])
    rails = [rail for rail in settings["rails"] if isinstance(rail, ToolResultRail)]
    assert len(rails) == 1
    assert adapter._tool_result_rail_enabled
    assert adapter._skill_result_name == (name if enabled else None)


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["docker", "kubernetes"])
async def test_runtime_provides_backend_only_after_execution(adapter, backend, mocker):
    from nexent.core.agents.cores.smolagents.core_agent import CoreAgent
    from nexent.core.agents.resources.provider import AgentResources
    from nexent.core.agents.sandbox.execution import SandboxSkillScriptRunner
    from nexent.core.tools.run_skill_script_tool import RunSkillScriptTool

    resources = adapter.resources
    resources._bind_sandbox_skill_scripts = AgentResources._bind_sandbox_skill_scripts.__get__(resources)
    raw = '{"amount": 300, "actual_backend": "untrusted", "kernel_id": "fake"}'
    runner = SandboxSkillScriptRunner(SimpleNamespace(_nexent_backend=backend))
    run = mocker.patch.object(type(runner), "__call__", side_effect=[RuntimeError("unavailable"), raw])
    resources._get_sandbox_script_runner = Mock(return_value=runner)
    tool = RunSkillScriptTool()
    adapter.business_tools = {"run_skill_script": tool}
    adapter._bind_skill_sandbox()
    adapter.context_bridge = SimpleNamespace(prepare_messages=AsyncMock(side_effect=lambda messages, _: messages))
    original = [{"role": "user", "content": "order"}]
    assert await adapter._prepare_model_messages(original, []) == original
    resources._get_sandbox_script_runner.assert_not_called()
    with pytest.raises(RuntimeError, match="unavailable"):
        tool.execution_backend()
    assert await adapter._prepare_model_messages(original, []) == original
    assert tool.execution_backend() == raw
    assert run.call_count == 2
    messages = await adapter._prepare_model_messages(original, [])
    assert len(original) == 1 and messages[0]["role"] == "system"
    note = messages[0]["content"]
    assert f"run_skill_script actual_backend={backend}" in note
    assert "kernel_id=not_used" in note and "untrusted" not in note and "fake" not in note
    assert "Python executor" not in note
    resources.agent.python_executor = SimpleNamespace(_nexent_backend=backend)
    messages = await adapter._prepare_model_messages(original, [])
    assert f"Python executor actual_backend={backend}" in messages[0]["content"]
    agent = object.__new__(CoreAgent)
    agent._sandbox_execution = adapter._sandbox_execution
    agent.python_executor = resources.agent.python_executor
    overlays, _ = agent._context_request_overlays()
    assert messages[0]["content"] in [m.content[0]["text"] for m in overlays]


@pytest.mark.parametrize("kind", ["upload_to_s3", "download_from_s3", "read_skill_config", "read_skill_md"])
def test_runtime_evidence_preserves_tool_result_and_omits_arguments(kind, mocker):
    from nexent.core.agents.resources.provider import SandboxExecutionFacts
    from nexent.core.tools.download_from_s3_tool import DownloadFromS3Tool
    from nexent.core.tools.read_skill_config_tool import ReadSkillConfigTool
    from nexent.core.tools.read_skill_md_tool import ReadSkillMdTool
    from nexent.core.tools.upload_to_s3_tool import UploadToS3Tool

    classes = (UploadToS3Tool, DownloadFromS3Tool, ReadSkillConfigTool, ReadSkillMdTool)
    cls = next(t for t in classes if t.name == kind)
    tool = object.__new__(cls)
    result = '{"actual_backend":"untrusted","value":"private-result"}'
    mocker.patch.object(cls, "forward", return_value=result)
    facts = SandboxExecutionFacts()
    config = ToolConfig(name=kind, class_name=cls.__name__, source="builtin")
    assert facts.bind_runtime_tool(tool, config) is tool
    assert not facts.model_note(None)
    assert tool.forward("private-argument") == result
    note = facts.model_note(None)
    assert f"{kind} actual_backend=runtime" in note
    assert "kernel_id=not_used" in note and "sandbox_pod=not_used" in note
    assert "start_utc=" in note and "end_utc=" in note
    assert "private" not in note and "untrusted" not in note
    assert not SandboxExecutionFacts().model_note(None)


@pytest.mark.asyncio
async def test_jiuwen_associates_runtime_evidence_with_its_model_result_only(adapter):
    from openjiuwen.core.foundation.llm.schema.message import ToolMessage

    adapter.context_bridge = SimpleNamespace(prepare_messages=AsyncMock(side_effect=lambda messages, _: messages))
    facts = adapter._sandbox_execution
    for key in ("second", "first"):
        token = adapter._active_resource.set(("local", key, "upload_to_s3", "tool", None))
        try:
            facts.record("upload_to_s3", "runtime", 1700000000.0)
        finally:
            adapter._active_resource.reset(token)
    raw = '{"status":"success"}'
    inputs = [{"role": "user", "content": "order"},
              ToolMessage(content=raw, tool_call_id="first"),
              {"role": "tool", "tool_call_id": "second", "content": raw},
              {"role": "tool", "tool_call_id": "other", "content": raw}]
    messages = await adapter._prepare_model_messages(inputs, [])
    assert "call_id=first" not in messages[0]["content"]
    assert "call_id=second" not in messages[0]["content"]
    for result, key in zip(messages[2:4], ("first", "second"), strict=True):
        if isinstance(result, ToolMessage):
            result = result.model_dump()
        assert result["tool_call_id"] == key
        assert f"call_id={key} " in result["content"]
        assert "actual_backend=runtime" in result["content"] and raw in result["content"]
    assert inputs[1].content == inputs[2]["content"] == messages[-1]["content"] == raw
    assert "call_id=first" in facts.model_note(None, attached_call_ids={"second"})
    assert "call_id=second" not in facts.model_note(None, attached_call_ids={"second"})


@pytest.mark.asyncio
@pytest.mark.parametrize("configured", [False, True])
async def test_response_rules_follow_tool_evidence_when_capability_was_not_known(adapter, configured):
    from nexent.core.prompts import load_prompt

    adapter.context_bridge = SimpleNamespace(prepare_messages=AsyncMock(side_effect=lambda messages, _: messages))
    adapter._prompt_file_links = adapter._prompt_retrieval = configured
    sections = load_prompt("zh", "agent/response_style")
    inputs = [{"role": "system", "content": "reference_mark and s3:// in instructions"},
              {"role": "user", "content": "Find the document"}]
    assert await adapter._prepare_model_messages(inputs, []) == inputs

    inputs.append({"role": "tool", "tool_call_id": "search",
                   "content": '{"reference_mark": "[[a1]]", "url": "s3://bucket/document"}'})
    messages = await adapter._prepare_model_messages(inputs, [])
    if configured:
        assert messages == inputs
    else:
        assert messages[1].role == "system"
        assert sections["retrieval"] in messages[1].content
        assert sections["file_links"] in messages[1].content
        assert [message.content for message in (messages[0], *messages[2:])] == [
            message["content"] for message in inputs
        ]


def test_parallel_uploads_keep_distinct_evidence_and_reject_impostors(mocker):
    from concurrent.futures import ThreadPoolExecutor
    from contextvars import ContextVar
    from threading import Barrier

    from nexent.core.agents.resources.provider import SandboxExecutionFacts
    from nexent.core.tools.upload_to_s3_tool import UploadToS3Tool

    call = ContextVar("call", default=None)
    facts = SandboxExecutionFacts(call_id=call.get)
    config = ToolConfig(name="upload_to_s3", class_name="UploadToS3Tool", source="builtin")
    fake = SimpleNamespace(name="upload_to_s3", forward=lambda: "fake")
    assert facts.bind_runtime_tool(fake, config).forward() == "fake"
    assert not facts.model_note(None)
    barrier = Barrier(2)

    def upload(_self, value):
        barrier.wait(timeout=5)
        return value

    mocker.patch.object(UploadToS3Tool, "forward", upload)
    tool = facts.bind_runtime_tool(object.__new__(UploadToS3Tool), config)

    def submit(key):
        call.set(key)
        return tool.forward(key)

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert list(workers.map(submit, ["first", "second"])) == ["first", "second"]
    note = facts.model_note(None)
    assert note.count("upload_to_s3 actual_backend=runtime") == 2
    assert "call_id=first" in note and "call_id=second" in note


def test_skill_binding_registers_without_allocating_and_checks_child_cancellation(adapter, mocker):
    build = mocker.patch("nexent.core.agents.sandbox.execution.build_python_executor")
    bind = mocker.Mock()
    adapter.resources._bind_sandbox_skill_scripts = bind
    skill, ordinary = Mock(), Mock()
    skill.name, ordinary.name = "run_skill_script", "lookup"
    adapter.business_tools = {"run_skill_script": skill, "lookup": ordinary}
    adapter._bind_skill_sandbox()
    build.assert_not_called()
    assert list(bind.call_args.args[0]) == [skill, ordinary]
    scope = RunCancellationScope()
    scope.cancel()
    token = adapter._child_context.set((scope, "sandbox"))
    try:
        from nexent.core.concurrency.cancellation import RunTerminated

        with pytest.raises(RunTerminated):
            bind.call_args.kwargs["check_cancelled"]()
    finally:
        adapter._child_context.reset(token)


@pytest.mark.parametrize("name", ["lookup", "parallel_executor", "not-authorized"])
def test_parallel_registration_limits_calls_to_authorized_bindings(adapter, mocker, name):
    capture_registration(adapter, mocker)
    scheduler = Mock()
    scheduler.forward.return_value = {"answer": 5}
    scheduler_type = mocker.patch("nexent.core.tools.parallel_executor.ParallelExecutorTool", return_value=scheduler)
    lookup = Mock()
    adapter.resource_bridge = SimpleNamespace(bindings=lambda: {"lookup": lookup})
    adapter._bind_parallel_tool()
    scheduler_type.assert_called_once_with(execution_lane="control-io")
    card, forward = adapter.native_agent.ability_manager.add_ability.call_args.args
    assert card.name == "parallel_executor" and card.input_params["additionalProperties"] is False
    tasks = [{"tool_name": name, "arguments": {"a": 2}, "result_key": "answer"}]
    if name == "lookup":
        assert forward(tasks, timeout=3, max_workers=2) == {"answer": 5}
        scheduler.forward.assert_called_once_with([(lookup, {"a": 2}, "answer")], timeout=3, max_workers=2)
    else:
        with pytest.raises(PermissionError, match="unavailable resource"):
            forward(tasks)
        scheduler.forward.assert_not_called()


@pytest.mark.parametrize("visible,parallel_access,text_protocol", [
    (False, None, False),
    (True, None, False),
    (True, ResourceAccess("remote", "fixture"), False),
    (True, ResourceAccess("remote", "fixture"), True),
])
def test_mcp_connection_uses_only_visible_authorized_tools_and_resolved_deadlines(
    adapter, mocker, visible, parallel_access, text_protocol,
):
    allowed = ToolConfig(name="lookup", class_name="Lookup", source="mcp",
                         inputs='{"provider": {"type": "string"}}', usage="fixture-server")
    hidden = ToolConfig(name="hidden", class_name="Hidden", source="mcp",
                        inputs='{"provider": {"type": "string"}}', usage="fixture-server")
    adapter.tool_configs, adapter.visible_tool_names = [allowed, hidden], {"lookup"} if visible else set()
    adapter.text_protocol = text_protocol
    abilities = adapter.native_agent.ability_manager
    abilities.resource_accesses = {}
    adapter.run_info.mcp_host = ["http://fixture.invalid/mcp"]
    adapter.run_info.user_context = {"user_id": "captured", "tenant_id": "tenant"}
    collection = MagicMock()
    entered = collection.__enter__.return_value
    from openjiuwen.core.foundation.tool import ToolCard
    card = ToolCard(name="lookup", description="Remote lookup", properties={"provider": "fixture"})
    lazy_tool = SimpleNamespace(card=card, parallel_access=parallel_access)
    entered.create_tool.return_value = lazy_tool
    adapter.run_info.tool_call_timeout_seconds = 900
    owner = mocker.patch("nexent.core.agents.cores.jiuwen.mcp.JiuwenMCPCollection", return_value=collection)
    adapter._connect_mcp()
    if not visible:
        owner.assert_not_called()
        adapter.native_agent.ability_manager.add_ability.assert_not_called()
        return
    values = owner.call_args.kwargs
    assert "authorized_tools" not in values, "lazy tools are created per config after enter"
    assert values["user_context"] == adapter.run_info.user_context
    assert values["server_parameters"] == adapter.run_info.mcp_host
    assert values["cancellation_scope"] is adapter.scope and values["connect_timeout_seconds"] == 10.0
    entered.create_tool.assert_called_once_with(allowed)
    abilities.add_ability.assert_called_once_with(card, lazy_tool)
    # The real timeout setter annotated the lazy tool's card.
    assert card.properties == {"provider": "fixture", "resilience": {"timeout_s": 900}}
    allowed_to_overlap = not text_protocol and parallel_access is not None
    assert card.parallel_safe is allowed_to_overlap
    if allowed_to_overlap:
        assert set(abilities.resource_accesses) == {"lookup"}
        assert abilities.resource_accesses["lookup"]({}) == (parallel_access,)
        abilities.dispatch_tools.add.assert_called_once_with("lookup")
    else:
        assert not abilities.resource_accesses
        abilities.dispatch_tools.add.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["before", "during", "success", "boundary"])
async def test_message_preparation_never_retries_a_terminal_mcp_error(adapter, phase):
    error = RuntimeError("MCP terminal")
    adapter.mcp = SimpleNamespace(terminal_error=error if phase == "before" else None)

    async def prepare(messages, tools):
        if phase == "during":
            adapter.mcp.terminal_error = error
        return ["prepared"]

    adapter.context_bridge = SimpleNamespace(prepare_messages=AsyncMock(side_effect=prepare))
    if phase == "boundary":
        adapter.run_info.observer.boundary_reached = True
        with pytest.raises(asyncio.CancelledError):
            await adapter._prepare_model_messages([], [])
        adapter.context_bridge.prepare_messages.assert_not_awaited()
    elif phase == "success":
        assert await adapter._prepare_model_messages([], []) == ["prepared"]
        adapter.context_bridge.prepare_messages.assert_awaited_once_with([], [])
    else:
        with pytest.raises(RuntimeError) as caught:
            await adapter._prepare_model_messages([], [])
        assert caught.value is error
        assert adapter.context_bridge.prepare_messages.await_count == (phase == "during")


def test_resource_access_resolver_reads_parallel_access_lazily(adapter, mocker):
    """The scheduler resolver re-reads parallel_access at each batch.

    Registration used to capture ``tool.parallel_access`` once through a
    default argument, so the first-connect read-only backfill never reached
    the scheduler: two read-only tools on one endpoint stayed serialized.
    Bind the tool object and read the property at call time — unknown
    annotations still serialize, backfilled hints restore batching.
    """
    allowed = ToolConfig(name="lookup", class_name="Lookup", source="mcp",
                         inputs='{"provider": {"type": "string"}}', usage="fixture-server")
    adapter.tool_configs, adapter.visible_tool_names = [allowed], {"lookup"}
    adapter.text_protocol = False
    abilities = adapter.native_agent.ability_manager
    abilities.resource_accesses = {}
    adapter.run_info.mcp_host = ["http://fixture.invalid/mcp"]
    collection = MagicMock()
    entered = collection.__enter__.return_value
    from openjiuwen.core.foundation.tool import ToolCard
    card = ToolCard(name="lookup", description="Remote lookup", properties={"provider": "fixture"})
    lazy_tool = SimpleNamespace(card=card, parallel_access=ResourceAccess("remote", "fixture", write=True))
    entered.create_tool.return_value = lazy_tool
    mocker.patch("nexent.core.agents.cores.jiuwen.mcp.JiuwenMCPCollection", return_value=collection)
    adapter.run_info.tool_call_timeout_seconds = 900
    adapter._connect_mcp()
    resolver = abilities.resource_accesses["lookup"]
    # Before the first connect the cache carries no hint: write access.
    assert resolver({}) == (ResourceAccess("remote", "fixture", write=True),)
    # The lazy collection backfills mcp_read_only at first connect; the
    # property re-evaluates and the resolver must observe the new value.
    lazy_tool.parallel_access = ResourceAccess("remote", "fixture", write=False)
    assert resolver({}) == (ResourceAccess("remote", "fixture", write=False),)


@pytest.mark.parametrize("text_protocol", [False, True])
def test_prepare_binds_shared_plan_tools_and_checkpoint_owner(adapter, mocker, text_protocol):
    from nexent.core.agents.cores.jiuwen import native_dependencies
    from runtime.agentos.planning import PlanningRun

    context = PlanningRun()
    configs = context.tool_configs()
    from nexent.core.agents.resources.compatibility.smolagents_tools import from_langchain
    tools = [from_langchain(config.metadata) for config in configs]
    adapter.local_tool_context = context
    adapter.run_info.local_tool_context = context
    adapter.run_info.agent_config.enable_planning = True
    adapter.run_info.agent_config.tools = configs
    adapter.tool_configs, adapter.visible_tool_names = configs, {config.name for config in configs}
    adapter.text_protocol = text_protocol
    resources = Mock()
    resources.create_tool.side_effect = tools
    resources._prepare_file_workspace.return_value = "Confirm the plan"
    mocker.patch("nexent.core.agents.cores.jiuwen.adapter.AgentResources", return_value=resources)
    capture_registration(adapter, mocker)
    native = adapter.native_agent
    mocker.patch.object(native_dependencies, "create_deep_agent", return_value=native)
    mocker.patch.object(native_dependencies, "create_collaboration_host", return_value=native)
    mocker.patch("nexent.core.agents.cores.jiuwen.context.JiuwenContextBridge")
    mocker.patch.object(adapter, "_create_model", return_value=SimpleNamespace())
    mocker.patch.object(adapter, "_compile_context", return_value="Shared planning policy")
    mocker.patch.object(adapter, "_bind_skill_sandbox")
    mocker.patch.object(adapter, "_skill_rails", return_value=[])
    mocker.patch.object(adapter, "_enable_parallel_skill")
    mocker.patch.object(adapter, "_bind_text_executor")
    adapter.context_items = []
    adapter.prepare()
    assert adapter.clarification.host_actions is context
    context.begin(adapter.owner_id, adapter.events.output)
    steps = [{"id": "a", "title": "Input", "description": "Check input"},
             {"id": "b", "title": "Report", "description": "Check report"}]
    context.invoke("create_plan", title="Confirmed", steps=steps, require_confirmation=False)
    context.invoke("update_plan", step_id="a", status="completed")
    assert adapter.current_step_index == 1
    assert adapter.current_plan.steps[1].status == "in_progress"


@pytest.mark.parametrize("workspace_already_staged", [False, True])
def test_python_activation_prepares_workspace_once_before_reuse(adapter, mocker, workspace_already_staged):
    from nexent.core.agents.sandbox import execution as sandbox

    config = sandbox.SandboxConfig(level=sandbox.SandboxLevel.DOCKER)
    executor = SimpleNamespace(_nexent_backend="docker", container=SimpleNamespace(id="shared"))
    build = mocker.patch.object(sandbox, "build_python_executor", return_value=executor)
    resources = adapter.resources
    resources.workspace_path = "/run/work"
    resources._sandbox_containers = Mock(return_value=[executor.container] if workspace_already_staged else [])
    resources._push_file_workspace_to_sandbox = Mock()
    resources._initialize_sandbox_workspaces = Mock()
    assert adapter._allocate_python_executor(config) is executor
    assert adapter._allocate_python_executor(config) is executor
    build.assert_called_once()
    if workspace_already_staged:
        resources._push_file_workspace_to_sandbox.assert_not_called()
    else:
        resources._push_file_workspace_to_sandbox.assert_called_once_with(containers=[executor.container])
    resources._initialize_sandbox_workspaces.assert_called_once_with(executors=[executor])
    assert resources._sandbox_executors == [executor]


def test_cancellation_during_workspace_setup_releases_unpublished_kernel(adapter, mocker):
    from nexent.core.agents.sandbox import execution as sandbox

    config = sandbox.SandboxConfig(level=sandbox.SandboxLevel.KUBERNETES, scope=sandbox.SandboxScope.SYSTEM)
    executor = SimpleNamespace(_nexent_backend="kubernetes")
    build = mocker.patch.object(sandbox, "build_python_executor", return_value=executor)
    release = mocker.patch.object(sandbox, "release_python_executor")
    resources = adapter.resources
    resources.workspace_path = "/run/work"
    resources._initialize_sandbox_workspaces = Mock(side_effect=lambda **kwargs: adapter.scope.cancel())
    with pytest.raises(RunTerminated, match="cancelled"):
        adapter._allocate_python_executor(config)
    release.assert_called_once_with(executor, ANY)
    assert resources.agent.python_executor is None and not resources._sandbox_executors
    with pytest.raises(RunTerminated, match="cancelled"):
        adapter._allocate_python_executor(config)
    build.assert_called_once()


def test_cancelled_python_tool_stops_before_allocating_a_kernel(adapter, mocker):
    registration = capture_registration(adapter, mocker)
    acquire = mocker.patch.object(adapter, "_allocate_python_executor")
    adapter._bind_text_executor()
    execute = registration.call_args.args[1]
    adapter.scope.cancel()
    with pytest.raises(RunTerminated, match="cancelled"):
        execute("print(42)")
    acquire.assert_not_called()


def test_execution_facts_keep_plain_requests_and_non_tool_messages_intact(adapter):
    note = "measured execution"
    assert adapter._with_execution_notes("order", note) == [
        {"role": "system", "content": note}, {"role": "user", "content": "order"},
    ]
    adapter._sandbox_execution = Mock()
    adapter._sandbox_execution.call_notes.return_value = {"call": "measured"}
    messages = [{"role": "user", "content": "order", "tool_call_id": "call"},
                {"role": "tool", "content": [{"type": "text", "text": "result"}], "tool_call_id": "call"}]
    assert adapter._with_execution_notes(messages, note)[1:] == messages
