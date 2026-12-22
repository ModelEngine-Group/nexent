# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise registered commands using controlled model and provider factories."""

import asyncio
import json
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from contracts.constants import environment
from nexent.core.agents.contracts.config import AgentConfig
from nexent.core.agents.sandbox.config import SandboxScope
from nexent.core.agents.sandbox.run_state import SandboxRunState
from nexent.core.concurrency import RunCancellationScope
from runtime.adapters.nexent.factory import build_run_info
from runtime.agentos.shell_session import ShellGrant, bind_turn
from shared.shell_workspace import RUN, shell_fixture

NAME = "run_sandbox_command"


@contextmanager
def _smolagents(info):
    from nexent.core.agents.cores.smolagents import agent as core

    factory = core.NexentAgent(
        observer=info.observer, model_config_list=[], stop_event=info.stop_event, cancellation_scope=info.cancellation_scope,
        sandbox_config=info.sandbox_config, workspace_path=info.workspace_path,
    )
    factory.core_run_info = info
    with patch.object(factory, "create_model", return_value=SimpleNamespace()), patch.object(
        core, "CoreAgent", side_effect=lambda **kw: SimpleNamespace(**kw, python_executor=kw["executor"]),
    ):
        try:
            agent = factory.create_single_agent(info.agent_config)
            executor = agent.python_executor
            from nexent.core.agents.cores.smolagents.core_agent import (
                _wrap_tool_for_observer,
            )

            for tool in agent.tools:
                _wrap_tool_for_observer(tool, info.observer, info.agent_config.name)
            executor.send_tools({tool.name: tool for tool in agent.tools})

            def invoke(command, args, **options):
                extra = "".join(f", {key}={value!r}" for key, value in options.items())
                expression = f"run_sandbox_command(command={command!r}, args={args!r}{extra})"
                executor(f"answer = {expression}")
                assert executor.remote is None
                return json.loads(executor.state["answer"])

            yield invoke
        finally:
            factory.close(publish_outputs=False)


@contextmanager
def _jiuwen(info):
    from nexent.core.agents.cores.jiuwen import native_dependencies
    from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter

    adapter = JiuwenAdapter(info)
    adapter.tool_configs = info.agent_config.tools
    adapter.visible_tool_names = {tool.name for tool in adapter.tool_configs}
    adapter.context_items = []
    with ExitStack() as stack:
        # Replace model/provider setup and host input staging. Keep the actual tool
        # registry, LocalFunction, managed worker and lazy sandbox binding.
        host = stack.enter_context(patch.object(native_dependencies, "create_collaboration_host"))
        stack.enter_context(patch.object(adapter, "_create_model", return_value=SimpleNamespace()))
        stack.enter_context(patch.object(adapter, "_compile_context", return_value="read"))
        stack.enter_context(patch("nexent.core.agents.cores.jiuwen.context.JiuwenContextBridge"))
        stack.enter_context(patch("nexent.core.agents.resources.provider.AgentResources._prepare_file_workspace",
                                  return_value="read"))
        try:
            adapter.prepare()
            tool, = [item for item in host.call_args.kwargs["tools"] if item.card.name == NAME]
            assert adapter.resources.agent.python_executor is None
            def invoke(command, args, **options):
                return json.loads(asyncio.run(tool.invoke({"command": command, "args": args, **options})))

            yield invoke
        finally:
            if adapter.resources is not None:
                adapter.resources.close(publish_outputs=False)


def check_receipts(info, expected):
    from infrastructure.agent_output.nexent_output import NexentOutputAdapter
    from infrastructure.agent_output.stream import AssistantMessageProjection

    adapter = NexentOutputAdapter()
    history = AssistantMessageProjection(persist_units=True)
    for raw in list(info.observer.message_query):
        for event in adapter.push(json.loads(raw)):
            history.project(json.dumps(event))
    receipts = [u for u in history.units if u["unit_type"] == "sandbox_execution"]
    assert len(receipts) == expected
    assert "private-body" not in str(receipts)
    for item in receipts:
        assert item["tool_call_id"]
        assert sum(u["unit_type"] == "tool" and u["tool_call_id"] == item["tool_call_id"]
                   and u["invocation_id"] == item["invocation_id"] for u in history.units) == 1


@pytest.mark.case_id("SHW-JOINT-D3-001")
@pytest.mark.stage("D3")
@pytest.mark.p1
@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
@pytest.mark.parametrize("access", ["read", "write"])
def test_SHW_JOINT_D3_001(tmp_path, monkeypatch, core, access):
    actor = SimpleNamespace(tenant_id="tenant", user_id="user")
    grant = ShellGrant(tenant_id=actor.tenant_id, agent_id=7, version_no=2, access=access)
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_SHELL_GRANTS", json.dumps([grant.model_dump()]))
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_SHELL_POLICY", "restricted")
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_DOCKER_WORKSPACE_SOURCE", "fixture")
    host = str(tmp_path / actor.user_id / RUN)
    with shell_fixture(tmp_path, SandboxScope.SYSTEM) as fixture:
        config = replace(fixture.a.config, failure_policy="error", extra_kwargs={})
        monkeypatch.setattr(environment, "NEXENT_SANDBOX_DOCKER_IMAGE", config.docker_image)
        agent = AgentConfig(name="test", description="test", model_name="model", tools=[], agent_id=7,
                            version_no=2, enable_planning=False)
        binding = bind_turn(agent, config, actor, RUN, host, grant, core, Mock())
        config.extra_kwargs = dict(fixture.a.config.extra_kwargs)
        info = build_run_info(sandbox_config=config, agent_config=agent, query="read", tenant_id=actor.tenant_id,
                              user_id=actor.user_id, model_config_list=[], workspace_run_id=RUN, workspace_path=host)
        info.sandbox_config.task_state = SandboxRunState(info)
        info._sandbox_commands = binding
        info.cancellation_scope = RunCancellationScope(info.stop_event)
        with (_smolagents if core == "smolagents" else _jiuwen)(info) as invoke:
            assert invoke("cat", ["inputs/sample"])["stdout"] == "hello\nworld\n"
            if access == "write":
                result = invoke("write_file", ["outputs/x"], content="private-body", mode="create")
                assert result["mutation"] == "committed"
            else:
                assert invoke("touch", ["outputs/x"])["status"] == "denied"
            check_receipts(info, 2)
