# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Keep each native Python delegation's resources and cancellation local to the call."""

import asyncio
import io
import tarfile
from threading import Event, Lock
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
from nexent.core.agents.orchestration.children import (
    child_invocation_factory,
    child_run_info,
)
from nexent.core.agents.resources.provider import AgentResources
from nexent.core.agents.sandbox.config import (
    SandboxConfig,
    SandboxLevel,
    SandboxScope,
    ShellPolicy,
)
from nexent.core.concurrency import LanePolicy, RunCancellationScope, ThreadManager
from nexent.core.utils.observer import MessageObserver


def run_info(**options):
    return AgentRunInfo(query="task", model_config_list=[], observer=MessageObserver(), stop_event=Event(),
                        agent_config=AgentConfig(name="agent", description="Agent", model_name="model", tools=[]),
                        **options)


@pytest.mark.parametrize("sandbox_scope", [SandboxScope.SYSTEM, SandboxScope.SESSION])
def test_python_children_use_parent_workspace_and_keep_nexent_policy(tmp_path, sandbox_scope):
    root = tmp_path / "root"
    root.mkdir()
    config = SandboxConfig(level=SandboxLevel.DOCKER, scope=sandbox_scope, network_disabled=True,
                           shell_policy=ShellPolicy.RESTRICTED, extra_kwargs={"workspace_root": str(tmp_path)})
    parent = run_info(workspace_path=str(root), workspace_run_id="root", sandbox_config=config,
                      minio_files=[{"object_name": "authorized"}])
    access_check = object()
    parent.agent_config.tools = [
        ToolConfig(name="download_from_s3", class_name="DownloadFromS3Tool", source="builtin",
                   params={"workspace_path": str(root)}, metadata={"validate_url_access": access_check}),
        ToolConfig(name="upload_to_s3", class_name="UploadToS3Tool", source="builtin",
                   params={"workspace_path": str(root)}, metadata={"run_id": "root"}),
        ToolConfig(name="read_file", class_name="ReadFileTool", source="local",
                   params={"init_path": str(root / "outputs")}),
    ]
    first, second = [child_run_info(parent, parent.agent_config, RunCancellationScope(), parallel_mode="sandbox")
                     for _ in range(2)]
    assert first.cancellation_scope is not second.cancellation_scope
    for info in (first, second):
        assert info.workspace_path == parent.workspace_path
        assert info.workspace_run_id is None
        assert info._parallel_workspace_parent is parent
        assert info.sandbox_config.output_dir == parent.sandbox_config.output_dir
        assert info.sandbox_config.extra_kwargs["workspace_root"] == str(tmp_path)
        assert info.sandbox_config.scope == config.scope and info.sandbox_config.level == config.level
        assert info.sandbox_config.network_disabled and info.sandbox_config.shell_policy == ShellPolicy.RESTRICTED
        assert info.sandbox_config.failure_policy == "error"
        assert info.minio_files == []
        download, upload, read = info.agent_config.tools
        assert download.params["workspace_path"] == upload.params["workspace_path"] == str(root)
        assert download.metadata["validate_url_access"] is access_check
        assert upload.metadata["run_id"] == parent.workspace_run_id
        assert read.params["init_path"] == str(root / "outputs")
    assert parent.sandbox_config.failure_policy == "local"
    assert parent.agent_config.tools[1].metadata["run_id"] == "root"
    assert parent.agent_config.tools[2].params["init_path"] == str(root / "outputs")


@pytest.mark.parametrize("mode", [None, "read_only", "sandbox"])
def test_child_factory_captures_current_dispatch_policy(tmp_path, mocker, mode):
    parent = run_info(workspace_path=str(tmp_path / "parent"), sandbox_config=SandboxConfig(level=SandboxLevel.DOCKER))
    scope = RunCancellationScope()
    active_mode = Mock(return_value=mode)
    invoke = mocker.patch("nexent.core.agents.orchestration.children.invoke_child", return_value="result")
    create = child_invocation_factory(parent, parallel_mode=active_mode if mode is not None else None)
    call = create(parent.agent_config, scope)
    active_mode.return_value = "different"
    assert call("Child task") == "result"
    child, task = invoke.call_args.args
    assert task == "Child task" and child.parallel_child_mode == mode
    assert child.cancellation_scope is scope and child.run_role == "subagent"
    assert child.workspace_path == parent.workspace_path


@pytest.mark.parametrize("scope", [SandboxScope.SESSION, SandboxScope.SYSTEM])
@pytest.mark.parametrize("publish", [True, False])
def test_delegation_only_parent_owns_shared_child_archive(tmp_path, mocker, scope, publish):
    if tmp_path.drive:
        pytest.skip("Docker archive transfer requires a POSIX workspace")
    root = tmp_path / "run"
    root.mkdir()
    config = SandboxConfig(level=SandboxLevel.DOCKER, scope=scope)
    parent = run_info(workspace_path=str(root), workspace_run_id="run", sandbox_config=config)
    uploader = Mock(uploaded_paths=set())
    owner = AgentResources(parent.observer, [], parent.stop_event, workspace_path=str(root),
                           sandbox_config=config, workspace_run_id="run")
    owner.core_run_info = parent
    owner.agent = SimpleNamespace(python_executor=None, tools={"upload_to_s3": uploader})
    container = Mock(id="shared")
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as tar:
        entry = tarfile.TarInfo("run/outputs/child.csv")
        entry.size = 3
        tar.addfile(entry, io.BytesIO(b"800"))
    container.get_archive.return_value = ([archive.getvalue()], {})
    container.exec_run.return_value.exit_code = 0
    executor = Mock(container=container, _nexent_backend="docker", _nexent_kernel_lease=True)
    build = mocker.patch("nexent.core.agents.sandbox.execution.build_python_executor", return_value=executor)
    mocker.patch("nexent.core.agents.sandbox.execution.release_python_executor")
    for _ in range(2):
        child = child_run_info(parent, parent.agent_config, RunCancellationScope(), parallel_mode="sandbox")
        adapter = JiuwenAdapter(child)
        adapter.scope = child.cancellation_scope
        adapter.resources = AgentResources(child.observer, [], child.stop_event, sandbox_config=child.sandbox_config,
                                           workspace_path=str(root))
        adapter.resources.core_run_info = child
        adapter.resources.agent = SimpleNamespace(python_executor=None, tools={"upload_to_s3": uploader})
        mocker.patch.object(adapter.resources, "_push_file_workspace_to_sandbox")
        mocker.patch.object(adapter.resources, "_initialize_sandbox_workspaces")
        adapter._allocate_python_executor(config)
        adapter._close_resources()
    uploader.forward.assert_not_called()
    container.get_archive.assert_not_called()
    owner.close(publish_outputs=publish)
    assert build.call_count == 2
    if publish:
        container.get_archive.assert_called_once_with(str(root))
        uploader.forward.assert_called_once_with(str(root / "outputs/child.csv"), "outputs/child.csv")
    else:
        container.get_archive.assert_not_called()
        uploader.forward.assert_not_called()
    if publish or scope == SandboxScope.SYSTEM:
        container.exec_run.assert_called_once_with(["rm", "-rf", "--", str(root)], user="0")
    else:
        container.exec_run.assert_not_called()
    assert not root.exists()


def test_child_initializes_kernel_without_recopying_parent_workspace(tmp_path, mocker):
    resources = AgentResources(MessageObserver(), [], Event(), workspace_path=str(tmp_path))
    inputs = mocker.patch.object(resources, "_prepare_workspace_inputs")
    push = mocker.patch.object(resources, "_push_file_workspace_to_sandbox")
    initialize = mocker.patch.object(resources, "_initialize_sandbox_workspaces")
    assert str(tmp_path) in resources._prepare_file_workspace("Child task", inherited=True)
    inputs.assert_not_called()
    push.assert_not_called()
    initialize.assert_called_once()


def test_session_child_leases_only_at_use_with_parent_holder(tmp_path, mocker):
    config = SandboxConfig(level=SandboxLevel.DOCKER, scope=SandboxScope.SESSION)
    parent = run_info(workspace_path=str(tmp_path), sandbox_config=config)
    shared = SimpleNamespace(session=object(), retain_owner_of=Mock())
    parent._sandbox_run_session = shared
    child = child_run_info(parent, parent.agent_config, RunCancellationScope(), parallel_mode="sandbox")
    adapter = JiuwenAdapter(child)
    adapter.scope = child.cancellation_scope
    adapter._sandbox_session = child._sandbox_run_session
    adapter.resources = SimpleNamespace(
        agent=SimpleNamespace(python_executor=None), _sandbox_executors=[], _bind_sandbox_skill_scripts=Mock(),
    )
    executor = mocker.patch("nexent.core.agents.sandbox.execution.build_python_executor")
    executor.return_value._nexent_backend = "docker"
    adapter._bind_skill_sandbox()
    executor.assert_not_called()
    assert adapter._allocate_python_executor(config) is executor.return_value
    assert executor.call_args.kwargs["session"] is shared.session
    shared.retain_owner_of.assert_called_once_with(executor.return_value)
    assert adapter.resources._sandbox_executors == [executor.return_value]


@pytest.mark.asyncio
async def test_rejected_sandbox_submission_returns_slot_and_resets_dispatch_context(mocker):
    adapter = JiuwenAdapter(run_info())
    adapter.scope = RunCancellationScope(adapter.run_info.stop_event)
    adapter.manager = Mock()
    adapter.manager.submit.side_effect = RuntimeError("worker rejected")
    adapter._native_call_names = {"call": "child"}
    adapter._parallel_children = {"child": "sandbox"}
    mocker.patch("nexent.core.agents.cores.jiuwen.collaboration.is_parallel_dispatch", return_value=True)
    handler = adapter._business_handler("child", Mock(), lane="control-io", collaborator=True, local_child=True)
    with pytest.raises(RuntimeError, match="worker rejected"):
        await handler({"task": "Read file"}, provider_call_id="call")

    assert adapter._child_context.get() == (None, None)
    assert not adapter._tool_executions and not adapter.scope.cancelled
    for _ in range(4):
        await asyncio.wait_for(adapter._python_child_slots.acquire(), timeout=1)
    assert adapter._python_child_slots.locked()


@pytest.mark.asyncio
async def test_one_native_child_timeout_keeps_parent_and_later_sibling_alive(mocker):
    adapter = JiuwenAdapter(run_info(collaboration_timeout_seconds=0.6))
    adapter.scope = RunCancellationScope(adapter.run_info.stop_event)
    adapter.manager = ThreadManager("child-timeout", {"control-io": LanePolicy(name="control-io", max_workers=2,
                                                                              max_queue_size=2)})
    adapter.manager.start()
    adapter._parallel_children = {"child": "sandbox"}
    adapter._native_call_names = dict.fromkeys(("slow", "peer"), "child")
    mocker.patch("nexent.core.agents.cores.jiuwen.collaboration.is_parallel_dispatch", return_value=True)
    slow_started, slow_stopped = Event(), Event()

    def forward(task):
        scope, mode = adapter._child_context.get()
        assert mode == "sandbox"
        if task == "slow":
            slow_started.set()
            assert scope.stop_event.wait(3)
            slow_stopped.set()
        else:
            assert slow_stopped.wait(3)
            assert not scope.cancelled
        return task

    handler = adapter._business_handler("child", forward, lane="control-io", collaborator=True, local_child=True)
    try:
        slow = asyncio.create_task(handler({"task": "slow"}, provider_call_id="slow"))
        deadline = asyncio.get_running_loop().time() + 0.4
        while not slow_started.is_set() and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.01)
        assert slow_started.is_set()
        await asyncio.sleep(0.2)
        results = await asyncio.gather(slow, handler({"task": "peer"}, provider_call_id="peer"), return_exceptions=True)
        assert isinstance(results[0], TimeoutError) and results[1] == "peer"
        assert not adapter.scope.cancelled
    finally:
        drained = await adapter.manager.shutdown(timeout=3)
    assert not drained.stuck_execution_ids


@pytest.mark.asyncio
async def test_native_python_batch_respects_the_parent_slot_limit(tmp_path, mocker):
    adapter = JiuwenAdapter(run_info(
        collaboration_timeout_seconds=4, workspace_path=str(tmp_path / "parent"),
        sandbox_config=SandboxConfig(level=SandboxLevel.DOCKER),
    ))
    adapter.scope = RunCancellationScope(adapter.run_info.stop_event)
    adapter.manager = ThreadManager("child-capacity", {"control-io": LanePolicy(name="control-io", max_workers=6,
                                                                               max_queue_size=4)})
    adapter.manager.start()
    call_ids = [f"child-{index}" for index in range(5)]
    adapter._parallel_children = {"child": "sandbox"}
    mocker.patch("nexent.core.agents.cores.jiuwen.collaboration.is_parallel_dispatch", return_value=True)
    adapter._native_call_names = dict.fromkeys(call_ids, "child")
    release, full = Event(), Event()
    starts = []
    lock = Lock()

    def forward(task):
        scope, mode = adapter._child_context.get()
        assert mode == "sandbox"
        info = child_run_info(adapter.run_info, adapter.run_info.agent_config, scope, parallel_mode=mode)
        with lock:
            starts.append(info.workspace_path)
            if len(starts) >= 4:
                full.set()
        assert release.wait(3)
        return task

    handler = adapter._business_handler("child", forward, lane="control-io", collaborator=True, local_child=True)
    batch = asyncio.gather(*(handler({"task": "same task"}, provider_call_id=call_id) for call_id in call_ids))
    try:
        async with asyncio.timeout(2):
            while not full.is_set():
                await asyncio.sleep(0.01)
        assert len(starts) == 4
    finally:
        release.set()
        results = await batch
        drained = await adapter.manager.shutdown(timeout=3)
    assert results == ["same task"] * len(call_ids)
    assert starts == [adapter.run_info.workspace_path] * len(call_ids)
    assert not drained.stuck_execution_ids
    with pytest.raises(PermissionError, match="accepted model call"):
        await handler({"task": "same task"}, provider_call_id=call_ids[0])


@pytest.mark.asyncio
@pytest.mark.parametrize("known_name", [None, "other-child"])
async def test_native_child_rejects_unrecognized_dispatch_before_submitting(known_name):
    adapter = JiuwenAdapter(run_info())
    adapter.scope = RunCancellationScope(adapter.run_info.stop_event)
    adapter.manager = Mock()
    adapter._native_call_names = {"call": known_name} if known_name else {}
    forward = Mock()
    handler = adapter._business_handler("child", forward, lane="control-io", collaborator=True, local_child=True)
    with pytest.raises(PermissionError, match="accepted model call"):
        await handler({"task": "same task"}, provider_call_id="call")
    adapter.manager.submit.assert_not_called()
    forward.assert_not_called()
