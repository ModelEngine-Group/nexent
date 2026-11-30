# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify dispatch, private workspaces, and artifact ownership for parallel Skills."""

import json
import shlex
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from openjiuwen.core.foundation.llm import ToolCall
from openjiuwen.core.foundation.tool import LocalFunction, ToolCard
from openjiuwen.core.single_agent.ability_manager import AbilityManager

from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter, _tool_schema
from nexent.core.agents.cores.jiuwen.collaboration import _CollaborationAbilityManager
from nexent.core.agents.cores.jiuwen.parallel_skills import ParallelSkillScripts, _script_params, _workspace_files
from nexent.core.agents.resources.provider import AgentResources
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel
from nexent.core.concurrency import RunCancellationScope
from nexent.core.concurrency.cancellation import RunTerminated
from nexent.core.tools.run_skill_script_tool import RunSkillScriptTool, SkillScriptExecutionError
from nexent.core.utils.observer import MessageObserver
from nexent.skills.skill_manager import SkillNotFoundError, SkillScriptNotFoundError


@pytest.fixture
def skill_binding(tmp_path):
    info = AgentRunInfo(
        query="Run two independent scripts", model_config_list=[], workspace_path=str(tmp_path / "run"),
        agent_config=AgentConfig(name="parent", description="Parent agent", model_name="model", tools=[]),
        observer=MessageObserver(), stop_event=Event(),
    )
    adapter = JiuwenAdapter(info)
    adapter.resources = SimpleNamespace(
        workspace_mapping=object(), agent=SimpleNamespace(
            python_executor=SimpleNamespace(_nexent_backend="docker", container=object()),
        ),
    )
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
        adapter.resources.agent.python_executor._nexent_backend = constraint
    original = tools[0]
    adapter._enable_parallel_skill(tools)
    assert tools == [original] and not tools[0].card.parallel_safe
    assert adapter._parallel_skill_name is None


@pytest.mark.asyncio
async def test_skill_binding_uses_owned_dispatch_only_for_parallel_batch(skill_binding, mocker):
    adapter, tools = skill_binding
    serial = AsyncMock(return_value="serial")
    parallel = AsyncMock(return_value="parallel")
    mocker.patch.object(adapter, "_business_handler", side_effect=[serial, parallel])
    adapter._enable_parallel_skill(tools)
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


def test_run_snapshot_does_not_copy_staged_skills_or_caches(tmp_path):
    (tmp_path / "outputs").mkdir()
    (tmp_path / "outputs" / "generated.py").touch()
    (tmp_path / "inputs").mkdir()
    (tmp_path / "inputs" / "attached.txt").touch()
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "private.py").touch()
    (tmp_path / "outputs" / "node_modules").mkdir()
    (tmp_path / "outputs" / "node_modules" / "cached.js").touch()
    assert {path.relative_to(tmp_path).as_posix() for path in _workspace_files(tmp_path)} == {
        "outputs/generated.py", "inputs/attached.txt",
    }


def test_run_snapshot_rejects_symbolic_links(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("outside the run", encoding="utf-8")
    workspace = tmp_path / "run"
    workspace.mkdir()
    try:
        (workspace / "link.txt").symlink_to(outside)
    except OSError as error:
        pytest.skip(f"Symbolic links are unavailable: {error}")

    with pytest.raises(ValueError, match="require regular files and directories"):
        list(_workspace_files(workspace))


def test_script_arguments_point_at_the_isolated_snapshot_when_using_absolute_run_paths():
    result = _script_params(
        '--input "/mnt/run/inputs/with spaces.txt" --output=/mnt/run/outputs/report.txt --base /mnt/run --other /mnt/run-2',
        "/mnt/run", "/mnt/isolated",
    )
    assert shlex.split(result) == [
        "--input", "/mnt/isolated/inputs/with spaces.txt",
        "--output=/mnt/isolated/outputs/report.txt", "--base", "/mnt/isolated", "--other", "/mnt/run-2",
    ]
    assert _script_params("", "/mnt/run", "/mnt/isolated") == ""


@pytest.fixture(params=["legacy", "bind"])
def script_workspace(tmp_path, mocker, request):
    parent = (tmp_path / "parent").resolve()
    (parent / "outputs").mkdir(parents=True)
    (parent / "outputs" / "same.txt").write_text("kept", encoding="utf-8")
    (parent / "inputs").mkdir()
    (parent / "inputs" / "source.txt").write_text("original input", encoding="utf-8")
    config = SandboxConfig(
        level=SandboxLevel.DOCKER, workspace_mode=request.param, container_workspace_root="/sandbox/workspaces",
        extra_kwargs={"shared_workspace": True, "workspace_volume_name": "fixture", "workspace_root": str(tmp_path)},
    )
    resources = AgentResources(
        MessageObserver(), [], Event(), sandbox_config=config, workspace_path=str(parent), user_id="fixture",
    )
    uploads = {}

    def store(stream, key):
        uploads[key] = stream.read()
        return True, key

    storage = Mock(default_bucket="fixture")
    storage.upload_fileobj.side_effect = store
    script = ToolConfig(
        name="run_skill_script", source="builtin", class_name="RunSkillScriptTool",
        params={"authorized_skill_names": ["sample"], "publish_file_artifacts": True},
    )
    upload = ToolConfig(name="upload_to_s3", source="builtin", class_name="UploadToS3Tool",
                        metadata={"minio_client": storage})
    runner = Mock()
    mocker.patch("nexent.core.agents.cores.jiuwen.parallel_skills.SandboxSkillScriptRunner", return_value=runner)
    manager = mocker.patch.object(RunSkillScriptTool, "_get_skill_manager").return_value
    container = Mock()
    container.exec_run.return_value.exit_code = 0
    container.exec_run.return_value.output = b"1000\n"
    parallel = ParallelSkillScripts(resources, SimpleNamespace(container=container), script, upload)
    return parent, parallel, runner, manager, uploads


@pytest.mark.parametrize("source", ["skill", "workspace"])
def test_parallel_skill_uploads_only_changed_outputs_from_its_private_snapshot(script_workspace, source):
    parent, parallel, runner, manager, uploads = script_workspace
    manager.load_skill.return_value = {"script_outputs": {"script.py": {
        "kind": "file",
        "mime_types": ["text/plain"],
    }}}
    scope = RunCancellationScope()
    workspaces = []

    def finish_process(*, working_directory, params, **_kwargs):
        workspace = Path(working_directory)
        workspaces.append(workspace)
        assert workspace != parent
        script_root = script_path_in_sandbox(parallel, workspace)
        assert shlex.split(params) == ["--input", str(script_root / "inputs" / "source.txt")]
        assert (workspace / "inputs" / "source.txt").read_text(encoding="utf-8") == "original input"
        (workspace / "inputs" / "source.txt").write_text("private change", encoding="utf-8")
        unchanged = workspace / "outputs" / "same.txt"
        assert unchanged.read_text(encoding="utf-8") == "kept"
        changed = workspace / "outputs" / "report.txt"
        changed.write_text("private result", encoding="utf-8")
        (workspace / "outputs" / "log.txt").write_text("run log", encoding="utf-8")
        if source == "workspace":
            return "script completed"
        return json.dumps({"status": "success", "artifacts": [
            {"kind": "file", "absolute_path": str(script_root / "outputs" / path.name), "file_name": filename,
             "mime_type": "text/plain", "file_size_bytes": path.stat().st_size}
            for path, filename in [(changed, "published.txt"), (unchanged, "untouched.txt")]
        ]})

    runner.side_effect = finish_process
    params = shlex.join(["--input", str(script_path_in_sandbox(parallel, parent) / "inputs" / "source.txt")])
    result = json.loads(parallel(
        scope, skill_name="sample", script_path="script.py", source=source, params=params,
    ))

    report_name = "published.txt" if source == "skill" else "report.txt"
    prefix = f"workspace/fixture/{workspaces[0].name}/outputs/"
    assert uploads == {prefix + report_name: b"private result", prefix + "log.txt": b"run log"}
    assert {artifact["name"]: artifact["object_name"] for artifact in result["artifacts"]} == {
        report_name: prefix + report_name,
        "log.txt": prefix + "log.txt",
    }
    assert "absolute_path" not in json.dumps(result)
    runner.cleanup.assert_called_once()
    assert list(parent.parent.iterdir()) == [parent]
    assert (parent / "inputs" / "source.txt").read_text(encoding="utf-8") == "original input"
    assert (parent / "outputs" / "same.txt").read_text(encoding="utf-8") == "kept"


def script_path_in_sandbox(parallel, workspace):
    mapping = parallel.resources.sandbox_config.bind_workspace()
    return mapping.to_container(workspace) if mapping is not None else workspace


def test_parallel_skill_without_new_outputs_returns_the_script_result(script_workspace):
    parent, parallel, runner, _, uploads = script_workspace
    runner.return_value = "no new files"

    result = parallel(RunCancellationScope(), skill_name="sample", script_path="script.py", source="workspace")

    assert result == "no new files"
    assert uploads == {}
    runner.cleanup.assert_called_once()
    assert list(parent.parent.iterdir()) == [parent]


@pytest.mark.parametrize("outcome", ["cancelled", "failed"])
def test_unsuccessful_parallel_skill_does_not_upload_and_removes_its_workspace(script_workspace, outcome):
    parent, parallel, runner, _, uploads = script_workspace
    scope = RunCancellationScope()

    def finish_process(*, working_directory, **_kwargs):
        (Path(working_directory) / "outputs" / "same.txt").write_text("discarded", encoding="utf-8")
        if outcome == "cancelled":
            scope.cancel()
            return "process returned"
        return json.dumps({"error": "process exited unsuccessfully"})

    runner.side_effect = finish_process
    error_type = RunTerminated if outcome == "cancelled" else SkillScriptExecutionError
    with pytest.raises(error_type, match="cancelled|process exited unsuccessfully"):
        parallel(scope, skill_name="sample", script_path="script.py", source="workspace")
    assert uploads == {}
    runner.cleanup.assert_called_once()
    assert list(parent.parent.iterdir()) == [parent]
    assert (parent / "outputs" / "same.txt").read_text(encoding="utf-8") == "kept"


def test_cancelled_parallel_skill_does_not_start_the_script(script_workspace):
    parent, parallel, runner, _, uploads = script_workspace
    scope = RunCancellationScope()
    scope.cancel()

    with pytest.raises(RunTerminated, match="cancelled"):
        parallel(scope, skill_name="sample", script_path="script.py", source="workspace")

    runner.assert_not_called()
    runner.cleanup.assert_called_once()
    assert uploads == {}
    assert list(parent.parent.iterdir()) == [parent]


@pytest.mark.parametrize("failure", [
    SkillNotFoundError, SkillScriptNotFoundError, FileNotFoundError, TimeoutError, RuntimeError,
])
def test_parallel_skill_propagates_runner_errors_without_publishing(script_workspace, failure):
    parent, parallel, runner, _, uploads = script_workspace
    error = failure("runner error")
    runner.side_effect = error

    with pytest.raises(failure) as raised:
        parallel(RunCancellationScope(), skill_name="sample", script_path="script.py", source="workspace")

    assert raised.value is error
    assert uploads == {}
    runner.cleanup.assert_called_once()
    assert list(parent.parent.iterdir()) == [parent]
