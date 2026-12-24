# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify native dispatch and a run's shared Skill binding."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter, _tool_schema
from nexent.core.agents.cores.jiuwen.collaboration import _CollaborationAbilityManager
from nexent.core.agents.cores.jiuwen.parallel import workspace_access
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel, SandboxScope
from nexent.core.agents.sandbox.execution import SandboxSkillScriptRunner
from nexent.core.concurrency import RunCancellationScope
from nexent.core.tools.run_skill_script_tool import RunSkillScriptTool
from nexent.core.utils.observer import MessageObserver
from openjiuwen.core.foundation.llm import ToolCall
from openjiuwen.core.foundation.tool import LocalFunction, ToolCard
from openjiuwen.core.single_agent.ability_manager import AbilityManager


@pytest.fixture
def skill_binding(tmp_path):
    info = AgentRunInfo(
        query="Run two independent scripts", model_config_list=[], workspace_path=str(tmp_path / "run"),
        agent_config=AgentConfig(name="parent", description="Parent agent", model_name="model", tools=[]),
        observer=MessageObserver(), stop_event=Event(),
        sandbox_config=SandboxConfig(level=SandboxLevel.DOCKER, scope=SandboxScope.SYSTEM),
    )
    adapter = JiuwenAdapter(info)
    adapter.resources = SimpleNamespace(workspace_mapping=object(), agent=SimpleNamespace(python_executor=None))
    script = ToolConfig(name="run_skill_script", source="builtin", class_name="RunSkillScriptTool")
    upload = ToolConfig(name="upload_to_s3", source="builtin", class_name="UploadToS3Tool")
    adapter.tool_configs = [script, upload]
    adapter.business_tools[script.name] = Mock()
    card = adapter._tool_card(name=script.name, input_params=_tool_schema(RunSkillScriptTool.inputs))
    native_tools = [LocalFunction(card, AsyncMock(return_value="original"))]
    return adapter, native_tools


@pytest.mark.parametrize("constraint", ["local", "kubernetes", "missing_uploader", "text", "no_workspace"])
def test_unsupported_parallel_skill_binding_remains_serial(skill_binding, constraint):
    adapter, tools = skill_binding
    if constraint == "missing_uploader":
        adapter.tool_configs.pop()
    elif constraint == "text":
        adapter.text_protocol = True
    elif constraint == "no_workspace":
        adapter.run_info.workspace_path = None
    else:
        adapter.run_info.sandbox_config = SandboxConfig(level=SandboxLevel(constraint), scope=SandboxScope.SYSTEM)
    original = tools[0]
    adapter._enable_parallel_skill(tools)
    assert tools == [original] and not tools[0].card.parallel_safe
    assert adapter._parallel_skill_name is None


@pytest.mark.asyncio
async def test_skill_binding_uses_owned_dispatch_only_for_parallel_batch(skill_binding, mocker):
    adapter, tools = skill_binding
    serial = AsyncMock(return_value="serial")
    parallel = AsyncMock(return_value="parallel")
    builder = mocker.patch.object(adapter, "_business_handler", side_effect=[serial, parallel])
    adapter._enable_parallel_skill(tools)
    serial_impl, parallel_impl = (call.args[1] for call in builder.call_args_list)
    bound_tool = adapter.business_tools["run_skill_script"]
    assert serial_impl is bound_tool.forward
    token = adapter._child_context.set((RunCancellationScope(), "sandbox"))
    try:
        parallel_impl(skill_name="sample", script_path="run.py")
    finally:
        adapter._child_context.reset(token)
    bound_tool.execute.assert_called_once_with(skill_name="sample", script_path="run.py", raise_execution_errors=True)
    assert adapter._parallel_skill_name == "run_skill_script"
    assert tools[0].card.parallel_safe is True
    manager = _CollaborationAbilityManager(adapter.owner_id)
    manager.dispatch_tools.add(adapter._parallel_skill_name)
    args = {"skill_name": "sample", "script_path": "script.py", "params": None, "source": "skill"}

    async def framework_dispatch(_manager, call, _session, _tag, _context):
        return await tools[0].invoke(args) if call.name == "run_skill_script" else "barrier"

    mocker.patch.object(AbilityManager, "_execute_single_tool_call", new=framework_dispatch)
    owned = SimpleNamespace(get_session_id=lambda: adapter.session_id)
    foreign = SimpleNamespace(get_session_id=lambda: "unowned")
    calls = [
        ToolCall(id=id_, type="function", name=name, arguments="{}")
        for id_, name in (
            ("batch-a", "run_skill_script"), ("batch-b", "run_skill_script"),
            ("barrier", "write_file"), ("standalone", "run_skill_script"),
        )
    ]
    tasks = [manager._execute_single_tool_call(call, owned) for call in calls]
    results = await manager._execute_parallel_tool_tasks(
        calls, tasks, {"run_skill_script": tools[0].card, "write_file": ToolCard(name="write_file", parallel_safe=False)},
    )
    assert results == ["parallel", "parallel", "barrier", "serial"]
    assert {call.kwargs["provider_call_id"] for call in parallel.await_args_list} == {"batch-a", "batch-b"}
    assert all(call.args == (args,) for call in parallel.await_args_list)
    serial.assert_awaited_once_with(args, provider_call_id="standalone")
    with pytest.raises(PermissionError, match="not owned"):
        await manager._execute_single_tool_call(calls[0], foreign)
    with pytest.raises(PermissionError, match="call ID is missing"):
        await manager._execute_single_tool_call(calls[0].model_copy(update={"id": ""}), owned)
    assert await tools[0].invoke(args) == "serial"
    assert serial.await_args.kwargs == {"provider_call_id": None}


@pytest.mark.asyncio
@pytest.mark.parametrize("level", [SandboxLevel.KUBERNETES, SandboxLevel.DOCKER])
async def test_script_overlaps_independent_runtime_reads_but_respects_workspace(skill_binding, level):
    adapter, tools = skill_binding
    adapter.run_info.sandbox_config = SandboxConfig(
        level=level, scope=SandboxScope.SYSTEM, workspace_access=object(),
        workspace_mode="bind", container_workspace_root="/mnt/nexent",
    )
    manager = _CollaborationAbilityManager(adapter.owner_id)
    resolver = adapter._enable_parallel_skill(tools)
    assert tools[0].card.parallel_safe
    script = tools[0].card.name
    manager.resource_accesses[script] = resolver
    names = [script, "read_skill_md", "read_skill_config"]
    cards = {name: ToolCard(name=name, parallel_safe=True) for name in names[1:]}
    cards[script] = tools[0].card

    def call(name, index):
        return ToolCall(id=str(index), type="function", name=name, arguments="{}")

    calls = [call(name, i) for i, name in enumerate(names)]
    started = set()
    ready = asyncio.Event()

    async def run(name):
        started.add(name)
        if len(started) == len(names):
            ready.set()
        await asyncio.wait_for(ready.wait(), timeout=2)
        return name

    results = await manager._execute_parallel_tool_tasks(calls, [run(n) for n in names], cards)
    assert results == names
    more = calls + [call(script, 3)]
    assert manager._batch_end(more, 0, cards) == (4 if level == SandboxLevel.DOCKER else 3)
    cards["read_file"] = ToolCard(name="read_file", parallel_safe=True)
    manager.resource_accesses["read_file"] = lambda _: (
        workspace_access(Path(adapter.run_info.workspace_path) / "outputs" / "report.csv"),
    )
    assert manager._batch_end(calls + [call("read_file", 4)], 0, cards) == 3
    assert manager._batch_end([call("read_file", 4), *calls], 0, cards) == 1
    assert adapter.resources.agent.python_executor is None


def test_kubernetes_skill_without_workspace_mapping_remains_serial(skill_binding):
    adapter, tools = skill_binding
    adapter.run_info.sandbox_config = SandboxConfig(
        level=SandboxLevel.KUBERNETES, scope=SandboxScope.SYSTEM, workspace_access=object(),
    )
    adapter.resources.workspace_mapping = None
    assert adapter._enable_parallel_skill(tools) is None
    assert not tools[0].card.parallel_safe


@pytest.fixture
def staging_runner(tmp_path, mocker):
    for name in ("one.py", "two.sh"):
        (tmp_path / name).write_text("script", encoding="utf-8")
    container = mocker.Mock()
    container.exec_run.return_value = SimpleNamespace(exit_code=0, output=b"")
    container.put_archive.return_value = True
    runner = SandboxSkillScriptRunner(
        SimpleNamespace(container=container, _nexent_backend="docker"),
        workspace_path="/run", pin_staged_skills=True,
    )
    manager = mocker.Mock()
    manager.resolve_skill_script.side_effect = lambda _name, path, **_: (str(tmp_path), str(tmp_path / path), path)
    return runner, container, manager, tmp_path


def test_concurrent_scripts_stage_one_package_and_normalize_shell_once(staging_runner):
    runner, container, manager, _ = staging_runner
    ready = Barrier(4)

    def stage(path):
        ready.wait(timeout=5)
        return runner._stage_skill(manager, "sample", path, "tenant", "/run/skills")

    with ThreadPoolExecutor(max_workers=4) as workers:
        results = list(workers.map(stage, ["one.py", "two.sh", "one.py", "two.sh"]))
    container.put_archive.assert_called_once()
    assert len({path.rsplit("/", 1)[0] for path, _ in results}) == 1
    assert sum(call.args[0][0] == "sed" for call in container.exec_run.call_args_list) == 1
    assert all(call.args[0][0] != "rm" for call in container.exec_run.call_args_list)
    runner.cleanup()
    assert sum(call.args[0][:3] == ["rm", "-rf", "--"] for call in container.exec_run.call_args_list) == 1


def test_failed_staging_is_retryable_and_pinned_package_survives_source_change(staging_runner):
    runner, container, manager, source = staging_runner
    container.put_archive.side_effect = [False, True]
    arguments = (manager, "sample", "one.py", "tenant", "/run/skills")

    with pytest.raises(RuntimeError, match="Failed to copy"):
        runner._stage_skill(*arguments)
    prepared = runner._stage_skill(*arguments)
    (source / "one.py").write_text("changed source", encoding="utf-8")
    assert runner._stage_skill(*arguments) == prepared
    assert container.put_archive.call_count == 2
    assert all(call.args[0][0] != "rm" for call in container.exec_run.call_args_list)
