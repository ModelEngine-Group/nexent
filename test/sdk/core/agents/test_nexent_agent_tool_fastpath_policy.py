# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run-local tool policy and deferred official-tool registration must agree."""

from contextlib import nullcontext
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from nexent.core.agents.contracts.config import AgentConfig, ExternalA2AAgentConfig, ToolConfig
from nexent.core.agents.cores.smolagents import agent as agent_module
from nexent.core.agents.cores.smolagents.agent import NexentAgent
from nexent.core.agents.cores.smolagents.tool_fastpath import DeferredToolExecutor
from nexent.core.agents.sandbox import execution as sandbox
from runtime.knowledge_base.tools.search_tool import KnowledgeBaseSearchTool
from nexent.core.tools.parallel_executor import ParallelExecutorTool
from nexent.core.tools.read_skill_config_tool import ReadSkillConfigTool
from nexent.core.utils.observer import MessageObserver
from runtime.knowledge_base.tools.search_tool import KnowledgeBaseSearchTool


@pytest.fixture
def policy_factory(mocker):
    factory = NexentAgent(
        observer=Mock(spec=MessageObserver), model_config_list=[], stop_event=Event(),
        sandbox_config=sandbox.SandboxConfig(level=sandbox.SandboxLevel.DOCKER, failure_policy="error"),
    )
    knowledge = object.__new__(KnowledgeBaseSearchTool)
    read = ReadSkillConfigTool(config_overrides={"demo": {"value": "rules"}}, authorized_skill_names=["demo"])
    script = Mock()
    script.name = "run_skill_script"
    tools = {tool.name: tool for tool in (knowledge, read, script)}
    configurations = [
        ToolConfig(name=tool.name, class_name=class_name, source=source, metadata={"schema_version": "v1"})
        for tool, class_name, source in (
            (knowledge, "KnowledgeBaseSearchTool", "local"),
            (read, "ReadSkillConfigTool", "builtin"),
            (script, "RunSkillScriptTool", "builtin"),
        )
    ]
    configurations[0]._knowledge_tool_class = KnowledgeBaseSearchTool
    create_tool = mocker.patch.object(factory, "create_tool", side_effect=lambda config: tools[config.name])
    mocker.patch.object(factory, "create_model", side_effect=lambda _: SimpleNamespace())
    mocker.patch.object(agent_module, "_wrap_tool_with_monitoring", side_effect=lambda tool, _, **kwargs: tool)
    core = mocker.patch.object(agent_module, "CoreAgent", side_effect=lambda **kwargs: SimpleNamespace(
        **kwargs, python_executor=kwargs["executor"],
    ))
    remote = Mock(_nexent_backend="docker", _nexent_session_container_group=None, _nexent_tool_bridge=None)
    build = mocker.patch.object(sandbox, "build_python_executor", return_value=remote)
    runner = mocker.patch.object(sandbox, "SandboxSkillScriptRunner")
    cleanup = mocker.patch.object(sandbox, "cleanup_executor")
    monitoring = Mock()
    monitoring.trace_agent_step.side_effect = lambda *args, **kwargs: nullcontext()
    mocker.patch.object(agent_module, "get_monitoring_manager", return_value=monitoring)
    config = AgentConfig(name="root", description="Policy regression", model_name="fixture", tools=configurations)
    yield SimpleNamespace(
        factory=factory, config=config, tools=tools, knowledge=knowledge, read=read,
        create_tool=create_tool, core=core, build=build, runner=runner, cleanup=cleanup,
    )
    factory._cleanup_sandbox()


def apply_policy(config, allowed, *, hidden=()):
    config.prompt_tool_policy_snapshot = {
        "enabled": list(allowed), "allowed": list(allowed), "system_default_hidden": list(hidden),
        "policy_version": "policy-1", "tool_schema_version": "v1",
    }


@pytest.mark.parametrize("selection", ["first-two", "middle-only", "first-only", "none", "all"])
@pytest.mark.parametrize("managed", [False, True], ids=["root", "child"])
def test_filtered_configuration_and_instances_stay_paired_without_starting_docker(policy_factory, selection, managed):
    e = policy_factory
    names = [config.name for config in e.config.tools]
    allowed = {
        "first-two": names[:2], "middle-only": names[1:2], "first-only": names[:1], "none": [], "all": names,
    }[selection]
    original = list(e.config.tools)
    apply_policy(e.config, allowed)
    e.factory.agent = e.factory.create_single_agent(e.config, _managed_context=managed)
    wrapper = e.factory.agent.python_executor
    assert isinstance(wrapper, DeferredToolExecutor)
    assert [call.args[0].name for call in e.create_tool.call_args_list] == allowed
    assert e.core.call_args.kwargs["tools"] == [e.tools[name] for name in allowed]
    expected_fastpath = {name: e.tools[name] for name in allowed if name != "run_skill_script"}
    assert wrapper._allowed_tools == expected_fastpath
    assert e.config.tools == original
    wrapper.send_tools({name: e.tools[name] for name in allowed})
    output = wrapper('value = "ready"\nprint(value)')
    assert output.logs.strip() == "ready"
    if e.read.name in allowed:
        assert '"value": "rules"' in wrapper('read_skill_config("demo")').output
    e.build.assert_not_called()
    e.runner.assert_not_called()


def test_schema_filtering_cannot_shift_official_implementation_matching(policy_factory):
    e = policy_factory
    names = [config.name for config in e.config.tools]
    e.config.tools[0].metadata = {"schema_version": "stale"}
    apply_policy(e.config, names)
    e.factory.agent = e.factory.create_single_agent(e.config)
    wrapper = e.factory.agent.python_executor
    assert [call.args[0].name for call in e.create_tool.call_args_list] == names[1:]
    assert wrapper._allowed_tools == {e.read.name: e.read}
    e.build.assert_not_called()


def test_hidden_executable_tools_use_execution_policy_instead_of_visible_registry(policy_factory):
    e = policy_factory
    apply_policy(e.config, [e.read.name], hidden=[e.knowledge.name])
    e.factory.agent = e.factory.create_single_agent(e.config)
    wrapper = e.factory.agent.python_executor
    assert wrapper._allowed_tools == {e.knowledge.name: e.knowledge, e.read.name: e.read}
    audit = e.factory.observer.add_message.call_args.args[2]
    assert e.read.name in audit and e.knowledge.name not in audit
    e.build.assert_not_called()


def test_filtered_same_class_mcp_tool_does_not_gain_official_host_eligibility(policy_factory):
    e = policy_factory
    e.config.tools[0].source = "mcp"
    apply_policy(e.config, [e.knowledge.name, e.read.name])
    e.factory.agent = e.factory.create_single_agent(e.config)
    assert e.factory.agent.python_executor._allowed_tools == {e.read.name: e.read}
    e.build.assert_not_called()


def test_collection_owned_mcp_binding_dispatches_without_allocating_a_kernel(policy_factory, mocker):
    from mcp.types import CallToolResult, TextContent
    from nexent.core.agents.resources.compatibility.smolagents_tools import (
        build_lazy_smolagents_tool,
    )
    from nexent.core.agents.resources.mcp import ManagedMCPToolCollection
    from nexent.core.concurrency import RunCancellationScope

    e = policy_factory
    endpoint = "http://fixture.invalid/mcp"
    collection = ManagedMCPToolCollection(
        manager=Mock(), server_parameters=[endpoint], cancellation_scope=RunCancellationScope(),
        tool_timeout_seconds=2, close_timeout_seconds=1, tool_builder=build_lazy_smolagents_tool,
    )
    mocker.patch.object(collection, "wrap_tool", side_effect=lambda binding: binding)
    rpc = mocker.patch.object(collection, "call_tool", return_value=CallToolResult(
        content=[TextContent(type="text", text="remote-result")],
    ))
    e.factory.mcp_tool_collection = collection
    e.create_tool.side_effect = collection.create_tool
    e.config.tools = [ToolConfig(
        source="mcp", class_name="echo", name="echo", usage=endpoint,
        inputs='{"text":{"type":"string","description":"Fixture input"}}',
    )]
    e.factory.agent = e.factory.create_single_agent(e.config)
    wrapper = e.factory.agent.python_executor
    binding, = collection.tools
    wrapper.send_tools({"echo": binding})
    assert wrapper('echo(text="input")').output == "remote-result"
    rpc.assert_called_once_with(endpoint, "echo", {"text": "input"})
    e.build.assert_not_called()


def test_filtered_out_tool_is_never_executed_or_migrated(policy_factory, mocker):
    e = policy_factory
    forward = mocker.patch.object(e.read, "forward", wraps=e.read.forward)
    apply_policy(e.config, [e.knowledge.name])
    e.factory.agent = e.factory.create_single_agent(e.config)
    wrapper = e.factory.agent.python_executor
    wrapper.send_tools({e.knowledge.name: e.knowledge})
    code = 'read_skill_config("demo")'
    wrapper(code)
    e.build.assert_called_once()
    assert e.build.return_value.call_args_list[-1].args == (code,)
    assert set(e.build.return_value.send_tools.call_args.args[0]) == {e.knowledge.name}
    forward.assert_not_called()


def test_disabled_fastpath_keeps_filtered_eager_factory_behavior(policy_factory):
    e = policy_factory
    e.factory.tool_fastpath_enabled = False
    apply_policy(e.config, [e.read.name])
    e.factory.agent = e.factory.create_single_agent(e.config)
    assert e.factory.agent.python_executor is e.build.return_value
    assert e.core.call_args.kwargs["tools"] == [e.read]
    e.build.assert_called_once()
    e.build.return_value.assert_called_once_with('[0, None]')


@pytest.mark.parametrize("require_isolation", [False, True])
def test_external_wrapper_dispatches_without_allocating_parent_kernel(policy_factory, mocker, require_isolation):
    from smolagents.local_python_executor import InterpreterError

    e = policy_factory
    e.config.tools = []
    e.config.external_a2a_agents = [ExternalA2AAgentConfig(
        agent_id="external", name="external_agent", url="https://agent.invalid", transport_type="http-polling",
    )]
    proxy = mocker.patch("nexent.core.agents.resources.a2a.ExternalA2AAgentProxy")
    proxy.return_value.sync_call.return_value = "invoice"
    e.factory.core_run_info = SimpleNamespace(require_remote_isolation=require_isolation)
    e.build.side_effect = AssertionError("A2A dispatch must not require a local kernel")
    agent = e.factory.create_single_agent(e.config)
    worker, = agent.managed_agents
    executor = agent.python_executor
    executor.send_tools({worker.name: worker})
    action = f'result = {worker.name}(task="get invoice")'
    if require_isolation:
        with pytest.raises(InterpreterError, match="isolation cannot be verified"):
            executor(action)
        proxy.assert_not_called()
    else:
        executor(action)
        assert executor.state["result"] == "invoice"
        proxy.return_value.sync_call.assert_called_once()
    e.build.assert_not_called()


@pytest.mark.parametrize("invalid", [
    None, "rebound_worker", "rebound_tool", "shadow_worker", "shadow_scheduler",
    "extra", "fake", "source", "nested", "reserved",
])
def test_parallel_delegation_only_uses_bound_workers_and_official_executor(policy_factory, mocker, invalid):
    e = policy_factory
    e.config.worker_agents = [
        AgentConfig(name=name, description=name, model_name="fixture", tools=[]) for name in ("left", "right")
    ]
    workers = {name: Mock(return_value=name.upper()) for name in ("left", "right")}
    for name, worker in workers.items():
        worker.name = name
    mocker.patch.object(e.factory, "_create_subagent_definition", side_effect=list(workers.values()))
    scheduler = ParallelExecutorTool() if invalid != "fake" else Mock()
    scheduler.name = "parallel_executor"
    e.config.tools = [ToolConfig(name=scheduler.name, class_name="ParallelExecutorTool",
                                 source="mcp" if invalid == "source" else "builtin")]
    e.tools[scheduler.name] = scheduler
    e.build.side_effect = RuntimeError("sandbox unavailable")
    executor = e.factory.create_single_agent(e.config).python_executor
    bound = {**workers, scheduler.name: scheduler}
    if invalid == "rebound_worker":
        bound["left"] = Mock()
    elif invalid == "rebound_tool":
        bound[scheduler.name] = ParallelExecutorTool()
    elif invalid in ("shadow_worker", "shadow_scheduler"):
        name = "left" if invalid == "shadow_worker" else scheduler.name
        executor.send_variables({name: Mock()})
    executor.send_tools(bound)
    code = 'results = parallel_executor(tasks=[(left, {"task": "A"}), (right, {"task": "B"})])'
    if invalid == "nested":
        code = code.replace('"A"', 'left(task="nested")')
    if invalid == "reserved":
        code = code.replace("results =", "__hidden =")
    if invalid:
        with pytest.raises(RuntimeError, match="sandbox unavailable"):
            executor(code + ("\nprint(1 + 1)" if invalid == "extra" else ""))
        for worker in workers.values():
            worker.assert_not_called()
        e.build.assert_called_once()
    else:
        executor(code + "\nprint(results)")
        workers["left"].assert_called_once_with(task="A")
        workers["right"].assert_called_once_with(task="B")
        assert executor.state["results"] == ["LEFT", "RIGHT"]
        e.build.assert_not_called()
