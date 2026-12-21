# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Shared task bootstrap and Skill execution on an already verified lease."""

from concurrent.futures import CancelledError
from pathlib import PurePosixPath
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from nexent.core.agents.resources.workspace import SandboxWorkspace, WorkspaceResources
from nexent.core.agents.sandbox import execution, task_guard
from nexent.core.concurrency.cancellation import RunCancellationScope


@pytest.mark.parametrize("mode", [0o100600, 0o040700])
def test_preopened_file_or_directory_refuses_dispatch(mocker, mode):
    mocker.patch.object(task_guard, "os")
    task_guard.os.listdir.return_value = ["0", "17"]
    task_guard.os.fstat.side_effect = [SimpleNamespace(st_mode=0o010600), SimpleNamespace(st_mode=mode)]
    mocker.patch.dict(task_guard.sys.modules, {"IPython": None})
    with pytest.raises(PermissionError, match="open file or directory"):
        task_guard._check_descriptors()
    task_guard.os.close.assert_not_called()


@pytest.fixture
def resources(tmp_path):
    run = "a" * 32
    mapping = SandboxWorkspace(tmp_path / "user" / run, PurePosixPath("/mnt/nexent/workdir/user") / run)
    config = execution.SandboxConfig(
        level=execution.SandboxLevel.DOCKER, scope=execution.SandboxScope.SYSTEM, workspace_mode="bind",
        container_workspace_root="/mnt/nexent/workdir",
        extra_kwargs={"workspace_root": str(tmp_path), "workspace_path": str(mapping.host_root)},
    )
    obj = WorkspaceResources()
    obj.workspace_path = str(mapping.host_root)
    obj.workspace_mapping = mapping
    obj.workspace_run_id = run
    obj.sandbox_config = config
    obj.stop_event = Event()
    config.task_verifier = Mock(return_value=mapping)
    return obj


@pytest.mark.parametrize("backend", ["docker", "kubernetes"])
def test_replayed_bootstrap_restricts_task_before_workspace_access(resources, backend):
    kernel = object.__new__(execution._JupyterKernelLease)
    kernel._nexent_backend = backend
    kernel._nexent_kernel_recovery_supported = True
    kernel.run_code_raise_errors = Mock()
    kernel.register_kernel_bootstrap_code = kernel.run_code_raise_errors
    kernel._confine_task(resources.workspace_mapping)
    resources._initialize_sandbox_workspaces_impl([kernel])
    code = "\n".join(call.args[0] for call in kernel.run_code_raise_errors.call_args_list)
    assert code.index("task_guard.py") < code.index("chdir(")
    assert str(resources.workspace_mapping.container_root) in code.split("chdir(")[0]
    compile(code, "<bootstrap>", "exec")


def test_kernel_replacement_confines_before_restoring_state(resources, mocker):
    kernel = object.__new__(execution._JupyterKernelLease)
    kernel._task_workspace = resources.workspace_mapping
    kernel._requests = Mock()
    kernel._logger = Mock()
    kernel._create_kernel = Mock(return_value="new")
    kernel._build_channels_url = Mock()
    kernel.kernel_id, kernel.base_url = "old", "https://fixture"
    kernel._cached_variables, kernel._cached_tools = {}, {}
    kernel._kernel_bootstrap_code = ["workspace"]
    order = []
    kernel.run_code_raise_errors = lambda code: order.append("guard" if "task_guard.py" in code else code)
    for name in ("send_variables", "send_tools"):
        mocker.patch("nexent.core.agents.sandbox.compatibility.RemotePythonExecutor." + name,
                     side_effect=lambda *args, label=name: order.append(label))
    kernel._replace_kernel_and_restore_state()
    assert order == ["guard", "send_variables", "send_tools", "workspace"]


def test_workspace_drift_stops_before_bootstrap(resources):
    resources.workspace_mapping = None
    kernel = Mock(_nexent_backend="docker")
    with pytest.raises(PermissionError):
        resources._initialize_sandbox_workspaces_impl([kernel])
    kernel.assert_not_called()


@pytest.mark.parametrize("port", [8080, 8888, 0, -1, 65536, True])
def test_task_cannot_allow_gateway_or_invalid_port(port, mocker):
    mocker.patch.object(task_guard.launcher, "check_identity", return_value=7)
    with pytest.raises(PermissionError, match="callback"):
        task_guard.confine("/mnt/nexent/workdir/user/" + "a" * 32, callback_port=port)


def test_shared_task_requires_network_controls(mocker):
    mocker.patch.object(task_guard.launcher, "check_identity", return_value=3)
    with pytest.raises(PermissionError, match="Landlock"):
        task_guard.confine("/mnt/nexent/workdir/user/" + "a" * 32)


@pytest.mark.parametrize("bridge,port", [
    (None, None), (SimpleNamespace(port=32101), 32101),
    (SimpleNamespace(_endpoint="http://10.2.3.4:5014/internal/sandbox/tool-invoke"), 5014),
])
def test_kernel_allows_only_existing_callback_port(resources, bridge, port):
    kernel = object.__new__(execution._JupyterKernelLease)
    kernel.run_code_raise_errors = Mock()
    kernel._nexent_tool_bridge = bridge
    kernel._confine_task(resources.workspace_mapping)
    code = kernel.run_code_raise_errors.call_args.args[0]
    assert f"callback_port={port}" in code


def test_docker_cancel_signals_only_the_live_exec_and_waits_for_exit(resources, mocker):
    api = Mock()
    api.exec_create.return_value = {"Id": "current"}
    stream = api.exec_start.return_value
    api.exec_inspect.return_value = {"ID": "current", "ContainerID": "shared", "ExitCode": 130, "Running": False}
    owner = SimpleNamespace(container=SimpleNamespace(id="shared", client=SimpleNamespace(api=api)))
    scope = RunCancellationScope()
    lease = execution.SandboxEnvironmentLease(owner, ("shared", "started"), scope.stop_event.is_set, Mock(), None)
    lease.task_workspace = resources.workspace_mapping
    lease.cancellation_scope = scope
    runner = execution.SandboxSkillScriptRunner(owner, workspace_mapping=resources.workspace_mapping,
                                               environment_lease=lease)
    send = mocker.patch.object(execution, "_docker_send")

    def frames(sock):
        assert sock is stream
        scope.cancel()
        send.assert_called_once_with(stream, b"0")
        assert lease._executions == 1
        yield b"started", None

    mocker.patch.object(execution, "_docker_frames", frames)
    with pytest.raises(CancelledError):
        runner._run_script_process(["python", "test.py"], demux=True)
    assert api.exec_create.call_args.kwargs["stdin"] is True
    assert "/usr/local/libexec/nexent/task_guard.py" in api.exec_create.call_args.args[1]
    api.exec_inspect.assert_called_once_with("current")
    assert lease._executions == 0
    stream.close.assert_called_once()


def test_docker_lost_stream_releases_only_after_original_exit(resources, mocker):
    owner = Mock()
    api = owner.container.client.api
    api.exec_create.return_value = {"Id": "owned"}
    api.exec_start.side_effect = OSError("lost")
    release = Mock()
    lease = execution.SandboxEnvironmentLease(owner, ("shared", "started"), Mock(), release, None)
    lease.task_workspace = resources.workspace_mapping
    lease.cancellation_scope = RunCancellationScope()
    runner = execution.SandboxSkillScriptRunner(owner, workspace_mapping=resources.workspace_mapping,
                                               environment_lease=lease)
    with pytest.raises(OSError, match="lost"):
        runner._run_script_process(["python", "test.py"])
    lease.close()
    api.exec_inspect.return_value = {"ID": "other", "ContainerID": "shared", "Running": False, "ExitCode": 0}
    api.inspect_container.return_value = {"Id": "shared", "State": {"StartedAt": "started", "Running": True}}
    lease._reconcile_docker_executions()
    release.assert_not_called()
    api.exec_inspect.return_value["ID"] = "owned"
    api.inspect_container.return_value["State"]["StartedAt"] = "restarted"
    lease._reconcile_docker_executions()
    release.assert_not_called()
    api.inspect_container.return_value["State"]["StartedAt"] = "started"
    api.exec_inspect.return_value["ExitCode"] = False
    lease._reconcile_docker_executions()
    release.assert_not_called()
    api.exec_inspect.return_value["ExitCode"] = 130
    lease._reconcile_docker_executions()
    lease._reconcile_docker_executions()
    release.assert_called_once_with(lease)
    assert api.exec_start.call_count == 1


@pytest.mark.parametrize("missing", ["exec", "container"])
def test_missing_shared_execution_evidence_cannot_release(missing):
    from docker.errors import NotFound

    api = Mock()
    api.inspect_container.return_value = {"Id": "shared", "State": {"StartedAt": "start", "Running": True}}
    api.exec_inspect.return_value = {"ID": "owned", "ContainerID": "shared", "Running": False, "ExitCode": 0}
    getattr(api, "exec_inspect" if missing == "exec" else "inspect_container").side_effect = NotFound("missing")
    assert not execution.SandboxEnvironmentLease.confirm_shared_exec(api, ("shared", "start"), "owned")


@pytest.mark.parametrize("area", ["inputs", "outputs", "tmp", "skills", ".cache"])
def test_no_fallback_on_unsafe_workspace_area(resources, mocker, area):
    launcher = task_guard.launcher
    mocker.patch.object(launcher, "check_identity", return_value=7)
    mocker.patch.object(launcher, "open_run", return_value=100)
    mocker.patch.object(launcher, "_protected")
    mocker.patch.object(task_guard, "os")
    restrict = mocker.patch.object(launcher, "restrict")

    def pin(parent, name, **kwargs):
        assert parent == 100 and kwargs["directory"]
        if name == area:
            raise PermissionError("unsafe")
        return 101

    mocker.patch.object(launcher, "_pin", pin)
    with pytest.raises(PermissionError, match="unsafe"):
        task_guard.confine(str(resources.workspace_mapping.container_root))
    restrict.assert_not_called()


@pytest.mark.parametrize("mode,expected", [("cancel", 130), ("timeout", 124), ("exit", 7)])
def test_only_own_group_is_stopped_before_reaping(mode, expected, mocker):
    os = mocker.patch.object(task_guard, "os")
    signal = mocker.patch.object(task_guard, "signal")
    os.waitid.return_value = object() if mode == "exit" else None
    mocker.patch.object(task_guard.select, "select", side_effect=[([], [], []), ([0], [], [])])
    launch = mocker.patch.object(task_guard.subprocess, "Popen")
    child = launch.return_value
    child.pid, child.returncode = 111, 7
    child.wait.side_effect = lambda: os.killpg.assert_called_once_with(111, signal.SIGKILL)
    assert task_guard.supervise(["python", "run.py"], 0 if mode == "timeout" else 3) == expected
    assert launch.call_args.kwargs["start_new_session"]
    child.wait.assert_called_once_with()
