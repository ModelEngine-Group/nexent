# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Shell grants cross both tool registries without exposing workspace authority to Python."""

import asyncio
import json
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.cores.smolagents.tool_fastpath import (
    DeferredToolExecutor,
    is_simple_whitelisted_action,
    shell_action_reference,
    shell_mutation_feedback,
)
from nexent.core.agents.orchestration.builtin_tools import (
    build_sandbox_command_tool_config,
)
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel, ShellPolicy
from nexent.core.agents.sandbox.run_state import SandboxRunState
from nexent.core.agents.sandbox.tool_policy import (
    CommandAccess,
    ShellAccess,
    bound_access,
)
from nexent.core.concurrency import RunCancellationScope
from nexent.core.tools.run_sandbox_command_tool import RunSandboxCommandTool
from nexent.core.utils.observer import MessageObserver, ProcessType

COMMAND = "run_sandbox_command"
READ = "run_sandbox_command('cat', ['inputs/sample'])"
WRITE = "run_sandbox_command('write_file', ['outputs/x'], content='private-body', mode='create')"


@pytest.fixture
def shell_run(tmp_path):
    def prepare(access, core="smolagents"):
        registration = build_sandbox_command_tool_config()
        upload = ToolConfig(name="upload_to_s3", class_name="UploadToS3Tool", source="builtin",
                            usage="builtin", params={"workspace_path": str(tmp_path)})
        agent = AgentConfig(
            name="test", description="fixture", model_name="model", tools=[registration, upload],
            agent_core=core, enable_planning=False, sandbox_policy={"shell_write_enabled": access != "read"},
        )
        config = SandboxConfig(level=SandboxLevel.DOCKER, failure_policy="error", shell_policy=ShellPolicy.RESTRICTED,
                               auto_sync_outputs=False)
        stop = Event()
        info = AgentRunInfo(
            query="inspect", model_config_list=[], agent_config=agent, observer=MessageObserver(lang="en"),
            stop_event=stop, cancellation_scope=RunCancellationScope(stop), sandbox_config=config,
            workspace_path=str(tmp_path), workspace_run_id="a" * 32, user_id="user", tenant_id="tenant",
        )
        config.task_state = SandboxRunState(info)
        config.task_verifier = Mock()
        info._sandbox_commands = CommandAccess(ShellAccess(access), lambda current: current is info, str(tmp_path))
        return info

    return prepare


@pytest.fixture
def transport(mocker):
    def dispatch(context, command, args, *, on_receipt, **options):
        write = command == "write_file"
        allowed = context.authorize(None, SimpleNamespace(mutating=write))
        on_receipt(SimpleNamespace(phase="completed" if allowed else "not_dispatched", instance="one" if allowed else None,
                                   method="exec", level="docker", scope="system", elapsed_ms=1, exit_code=0))
        if not allowed:
            return {"status": "denied"}
        result = {"status": "success", "exit_code": 0}
        if write:
            result["mutation"] = "committed"
        return result

    return mocker.patch("nexent.core.tools.run_sandbox_command_tool.execute_command", side_effect=dispatch)


@pytest.mark.parametrize("access", ["read", "write", "python"])
def test_smolagents_dispatch_and_revocation(shell_run, transport, mocker, access):
    from nexent.core.agents.cores.smolagents import agent as core
    from nexent.core.agents.cores.smolagents.core_agent import _wrap_tool_for_observer

    info = shell_run(access)
    factory = core.NexentAgent(info.observer, [], info.stop_event, cancellation_scope=info.cancellation_scope,
                               sandbox_config=info.sandbox_config, workspace_path=info.workspace_path)
    factory.core_run_info = info
    factory.tool_fastpath_enabled = access != "write"
    mocker.patch.object(factory, "create_model", return_value=SimpleNamespace())
    mocker.patch.object(core, "CoreAgent", side_effect=lambda **kw: SimpleNamespace(**kw))
    try:
        agent = factory.create_single_agent(info.agent_config)
        tools = {tool.name: tool for tool in agent.tools}
        assert "upload_to_s3" not in tools
        tool = tools[COMMAND]
        assert ("content" in tool.inputs) == (access != "read")
        assert ("write_file" in tool.inputs["args"]["description"]) == (access != "read")
        _wrap_tool_for_observer(tool, info.observer, "test")
        executor = agent.executor
        executor.send_tools(tools)
        executor("answer = " + (READ if access == "read" else WRITE))
        assert json.loads(executor.state["answer"])["status"] == "success"
        assert executor.remote is None and transport.call_count == 1
        if access == "write":
            executor("answer = run_sandbox_command('write_file', ['outputs/second'], 'private-body', 'create')")
            assert json.loads(executor.state["answer"])["mutation"] == "committed"
            assert transport.call_args.kwargs["content"] == "private-body"
            events = [json.loads(message) for message in info.observer.message_query]
            assert [event["tool_arguments"] for event in events if event["type"] == ProcessType.TOOL.value] == [
                {"command": "write_file", "args": [path], "mode": "create"}
                for path in ("outputs/x", "outputs/second")
            ]
        assert "private-body" not in str(list(info.observer.message_query))
        if access != "python":
            with pytest.raises(PermissionError):
                executor("print(42)")
            with pytest.raises(PermissionError):
                executor("x = 1")
        info.sandbox_config.network_disabled = False
        with pytest.raises(PermissionError):
            bound_access(info)
        info._sandbox_commands = None
        assert json.loads(tool.forward("cat", ["inputs/sample"]))["status"] == "denied"
        with pytest.raises(PermissionError):
            RunSandboxCommandTool(info, info.agent_config.tools[0])
    finally:
        factory.close(publish_outputs=False)


def test_command_after_promotion_is_literal_only_and_never_forwarded():
    run = Mock(return_value="done")
    skill = Mock(return_value="skill")
    tools = {COMMAND: run, "run_skill_script": skill}
    executor = DeferredToolExecutor(Mock(), Mock(), tools, workspace=object())
    executor.send_tools(tools)
    executor.remote = Mock()
    assert COMMAND not in executor._remote_tools()
    assert "run_skill_script" not in executor._remote_tools()
    for code in (READ, "run_skill_script('demo')"):
        executor(code)
    run.assert_called_once_with("cat", ["inputs/sample"])
    skill.assert_called_once_with("demo")
    for code in ("x = " + READ, "run_sandbox_command('cat', paths)", READ + "; print(1)", "run_skill_script(name)"):
        with pytest.raises(ValueError, match="standalone"):
            executor(code)
    assert executor._workspace_action("print('run_skill_script')") is None
    assert executor._workspace_action("run_skill_script(") is None
    executor.remote.assert_not_called()


def test_large_body_allowance_only_applies_to_one_literal_command():
    body = WRITE.replace("private-body", "x" * 65536)
    for code in (body, "result = " + body):
        assert is_simple_whitelisted_action(code, {COMMAND}, {})
    for code in (body + "; print(1)", body.replace(COMMAND, "other"), body.replace("content=", "content=str(") + ")"):
        assert not is_simple_whitelisted_action(code, {COMMAND, "other"}, {})


def test_private_values_are_not_replayed_in_command_history():
    assert "inputs/sample" in shell_action_reference(READ)
    assert "write_file (create)" in shell_action_reference(WRITE)
    assert "private-body" not in shell_action_reference(WRITE)
    assert "secret" not in shell_action_reference("run_sandbox_command('grep', ['secret', 'inputs/sample'])")
    assert "Do not retry" in shell_action_reference(WRITE.replace("outputs/x", "../untrusted"))
    for code in ("(", "other()", "run_sandbox_command(*args)", "run_sandbox_command(**{})",
                 "run_sandbox_command('cat', ['../untrusted'])"):
        assert shell_action_reference(code) == "[sandbox command]"


def test_mutation_feedback_requires_a_definitive_result():
    result = dict(status="success", exit_code=0, mutation="committed")
    assert shell_mutation_feedback(json.dumps(result)) == "committed"
    assert shell_mutation_feedback('{"mutation":"unknown"}') == "unknown"
    for value in (None, "invalid", "[]", json.dumps(dict(result, exit_code=False)), json.dumps(dict(result, status="error"))):
        assert shell_mutation_feedback(value) is None


@pytest.mark.parametrize("access", ["read", "write", "python"])
def test_jiuwen_registered_abilities_follow_grant(shell_run, mocker, transport, access):
    from nexent.core.agents.cores.jiuwen import native_dependencies
    from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter

    info = shell_run(access, "jiuwen")
    adapter = JiuwenAdapter(info)
    adapter.tool_configs = info.agent_config.tools
    adapter.visible_tool_names = {COMMAND}
    adapter.context_items = []
    host = mocker.patch.object(native_dependencies, "create_collaboration_host")
    mocker.patch.object(adapter, "_create_model", return_value=SimpleNamespace())
    mocker.patch.object(adapter, "_compile_context", return_value="read")
    mocker.patch("nexent.core.agents.cores.jiuwen.context.JiuwenContextBridge")
    mocker.patch("nexent.core.agents.resources.provider.AgentResources._prepare_file_workspace", return_value="read")
    try:
        adapter.prepare()
        tool, = [item for item in host.call_args.kwargs["tools"] if item.card.name == COMMAND]
        assert tool.card.input_params["additionalProperties"] is False
        assert ("content" in tool.card.input_params["properties"]) == (access != "read")
        if access != "read":
            hint = tool.card.input_params["properties"]["args"]["description"]
            assert "write_file" in hint and "one path" in hint and "content" in hint
        result = asyncio.run(tool.invoke({"command": "cat", "args": ["inputs/sample"]}))
        assert json.loads(result)["status"] == "success"
        assert adapter.resources.agent.python_executor is None

        abilities = {card.name: registered for (card, registered), _ in adapter.native_agent.ability_manager.add_ability.call_args_list}
        if access != "python":
            assert "nexent_execute_python" not in abilities
            return

        python = abilities["nexent_execute_python"]
        adapter.resource_bridge = Mock()
        adapter.resource_bridge.bindings.return_value = {COMMAND: tool, "upload_to_s3": Mock()}
        executor = Mock(_nexent_backend="docker", container=None)
        allocate = mocker.patch("nexent.core.agents.sandbox.execution.build_python_executor", return_value=executor)
        mocker.patch("nexent.core.agents.sandbox.execution.release_python_executor")
        mocker.patch.object(adapter.resources, "_initialize_sandbox_workspaces")
        mocker.patch("nexent.core.agents.sandbox.execution._execute_with_tool_context",
                     return_value=SimpleNamespace(output=42, logs="", is_final_answer=False))
        result = asyncio.run(python.invoke({"code": "6 * 7"}))
        assert json.loads(result)["output"] == "42"
        assert allocate.call_count == 1
        executor.send_tools.assert_called_once_with({})
        with pytest.raises(ValueError, match="directly"):
            asyncio.run(python.invoke({"code": WRITE}))
        assert "private-body" not in str(list(info.observer.message_query))
        info.sandbox_config.network_disabled = False
        with pytest.raises(PermissionError, match="revoked"):
            asyncio.run(python.invoke({"code": "1"}))
        assert transport.call_count == 1
    finally:
        if adapter.resources is not None:
            adapter.resources.close(publish_outputs=False)


def test_failed_shell_setup_never_publishes_outputs(shell_run, mocker):
    from nexent.core.agents.cores.smolagents import runner

    factory = mocker.patch.object(runner, "NexentAgent").return_value
    factory.create_single_agent.side_effect = ValueError("configuration rejected")
    with pytest.raises(ValueError, match="configuration rejected"):
        runner._run_with_resources(shell_run("write"))
    factory.close.assert_called_once_with(publish_outputs=False)


@pytest.mark.parametrize("mutation,expected", [("committed", "completed successfully"), ("unknown", "unknown outcome")])
def test_shell_step_history_explains_mutation_without_replaying_contents(mutation, expected):
    from nexent.core.agents.contracts.config import GuardrailRule
    from smolagents.memory import ActionStep
    from smolagents.monitoring import Timing
    from test_guardrail_checkpoints import KEYWORD, _make_step_agent, _msg

    rule = GuardrailRule(name="confidential", pattern=KEYWORD, severity="mask")
    agent = _make_step_agent(rule, [_msg("user", "write")], model_output=f"<code>{WRITE}</code>")
    agent.verification_controller.config.step_verification_enabled = False
    agent.python_executor._workspace = object()
    result = json.dumps({"status": "success", "exit_code": 0, "mutation": mutation})
    agent.python_executor.return_value = SimpleNamespace(output=result, logs="", is_final_answer=False)
    step = ActionStep(step_number=1, timing=Timing(start_time=0))
    list(agent._step_stream(step))
    assert expected in step.execution_fields["SHELL_STATUS"]
    assert "Do not repeat" in step.execution_fields["SHELL_STATUS"]
    assert step.code_action == "[sandbox command]"
    assert "outputs/x" in step.tool_calls[0].arguments
    assert "private-body" not in step.model_output
