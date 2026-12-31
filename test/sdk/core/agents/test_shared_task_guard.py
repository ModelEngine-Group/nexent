# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Shared task bootstrap and Skill execution on an already verified lease."""

import json
from concurrent.futures import CancelledError
from pathlib import PurePosixPath
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, mock_open

import pytest
from nexent.core.agents.resources.workspace import SandboxWorkspace, WorkspaceResources
from nexent.core.agents.sandbox import execution, task_guard
from nexent.core.concurrency.cancellation import RunCancellationScope


@pytest.mark.parametrize("mode", [0o100600, 0o040700])
def test_preopened_file_or_directory_refuses_dispatch(mocker, mode):
    mocker.patch.object(task_guard, "os")
    task_guard.os.listdir.return_value = ["0", "17"]
    task_guard.os.fstat.side_effect = [SimpleNamespace(st_mode=0o010600), SimpleNamespace(st_mode=mode)]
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
    assert code.index("_nexent_task_policy") < code.index("chdir(")
    assert str(resources.workspace_mapping.container_root) in code.split("chdir(")[0]
    compile(code, "<bootstrap>", "exec")


def test_kernel_replacement_confines_before_restoring_state(resources, mocker):
    kernel = object.__new__(execution._JupyterKernelLease)
    kernel._task_workspace = resources.workspace_mapping
    kernel._requests = Mock()
    kernel._requests.delete.return_value.status_code = 204
    kernel._assert_docker_generation, kernel._docker_references = Mock(), Mock()
    kernel._generation = ("container", "start")
    kernel._journal_kernel = True
    kernel._logger = Mock()
    kernel._create_kernel = Mock(return_value="new")
    kernel._build_channels_url = Mock()
    kernel.kernel_id, kernel.base_url = "old", "https://fixture"
    kernel._cached_variables, kernel._cached_tools = {}, {}
    kernel._kernel_bootstrap_code = ["workspace"]
    order = []
    kernel.run_code_raise_errors = lambda code: order.append("guard" if "_nexent_task_policy" in code else code)
    for name in ("send_variables", "send_tools"):
        mocker.patch("nexent.core.agents.sandbox.compatibility.RemotePythonExecutor." + name,
                     side_effect=lambda *args, label=name: order.append(label))
    kernel._replace_kernel_and_restore_state()
    assert order == ["guard", "send_variables", "send_tools", "workspace"]
    kernel._docker_references.add.assert_called_once_with(kernel._generation, "kernel", "new", "old")
    kernel._requests.delete.return_value.status_code = 404
    with pytest.raises(RuntimeError, match="unconfirmed"):
        kernel._replace_kernel_and_restore_state()
    kernel._requests.delete.return_value.status_code = 204
    kernel._closed = False
    kernel.cleanup()
    kernel._docker_references.finish.assert_called_once_with("new")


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
    assert f"'callback_port': {port}" in code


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
    runner.cleanup = Mock()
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
    runner.cleanup.assert_not_called()
    api.exec_inspect.return_value["ExitCode"] = 130
    lease._reconcile_docker_executions()
    lease._reconcile_docker_executions()
    runner.cleanup.assert_called_once_with()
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


@pytest.mark.skipif(task_guard.sys.platform != "linux", reason="Linux syscall and descriptor ABI")
@pytest.mark.parametrize("online, restricted", [(False, False), (True, False), (False, True)])
def test_task_policy_grants_only_pinned_paths_and_callback(resources, mocker, online, restricted):
    import ctypes
    import errno
    import os

    launcher = task_guard.launcher
    libc = mocker.patch.object(ctypes, "CDLL").return_value
    libc.prctl.return_value = 0
    mocker.patch.object(launcher, "open", mock_open(read_data="CapEff: 0\nCapPrm: 0\n"), create=True)
    fs = mocker.patch.object(launcher, "os", wraps=os)
    mocker.patch.object(task_guard, "os", fs)
    for key in ("O_PATH", "O_DIRECTORY", "O_CLOEXEC", "O_NOFOLLOW"):
        setattr(fs, key, getattr(os, key))
    fs.getresuid.return_value = (1000,) * 3
    fs.geteuid.return_value = 1000
    fs.listdir.return_value = ["11"]

    def inspect_fd(fd):
        if fd == 11:
            raise OSError(errno.EBADF, "closed")
        return SimpleNamespace(st_uid=0, st_mode=0o40750)

    fs.fstat.side_effect = inspect_fd
    fs.open.side_effect = [21, FileNotFoundError(), 22, 23, 24, 25, 26, FileNotFoundError(), 27, 28]
    fs.close = Mock()
    paths, rights, ports = {}, {}, []

    def syscall(number, *args):
        if number == launcher._OPENAT2:
            parent, name, how, _ = args
            if name == b"skills":
                ctypes.set_errno(errno.ENOENT)
                return -1
            assert how._obj.resolve & launcher._NO_SYMLINKS
            if parent != -100:
                assert how._obj.resolve & launcher._BENEATH
            paths[name] = 30 + len(paths)
            return paths[name]
        if number == launcher._CREATE_RULESET:
            return 5 if args[-1] == 1 else 60
        if number == launcher._ADD_RULE:
            fd, kind, ref, _ = args
            assert fd == 60
            if kind == 2:
                ports.append(ref._obj[1])
            else:
                rights[ref._obj.fd] = ref._obj.access
            return 0
        assert number == launcher._RESTRICT_SELF and args[0] == 60
        return 0

    libc.syscall.side_effect = syscall
    task_guard.confine(str(resources.workspace_mapping.container_root), callback_port=5014,
                       network_enabled=online, restricted=restricted)
    expected = {5014, 19091} if restricted else {5014, 80, 443} if online else {5014}
    assert set(ports) == expected
    assert rights[paths[b"inputs"]] == launcher._READ_FILE | launcher._READ_DIR
    assert all(rights[paths[name]] & launcher._WRITE_FILE for name in (b"outputs", b"tmp", b".cache"))
    assert rights[21] & launcher._EXECUTE and not rights[21] & launcher._WRITE_FILE
    assert not (set(paths.values()) - {paths[n] for n in (b"inputs", b"outputs", b"tmp", b".cache")}) & rights.keys()
    network_files = [25, 26, 27, 28] if online else [25] if restricted else []
    assert all(not rights[fd] & launcher._WRITE_FILE for fd in network_files)
    assert sorted(c.args[0] for c in fs.close.call_args_list) == sorted([*paths.values(), 21, 22, 23, 24, 60, *network_files])


def test_supervisor_forwards_only_confirmed_session(mocker):
    os = mocker.patch.object(task_guard, "os")
    mocker.patch.object(task_guard, "signal")
    os.waitid.side_effect = [None, object()]
    os.read.return_value = b"1"
    mocker.patch.object(task_guard.select, "select", side_effect=[([], [], []), ([0], [], [])])
    launch = mocker.patch.object(task_guard.subprocess, "Popen")
    child = launch.return_value
    child.returncode = 0
    assert task_guard.supervise(["--confirm-session", "python", "script"], 3) == 0
    assert launch.call_args.args[0] == ["python", "script"]
    os.write.assert_called_once_with(child.stdin.fileno(), b"1")
    child.wait.assert_called_once()


@pytest.mark.parametrize("preexisting", [True, False])
def test_reconciliation_requires_exit_and_final_file_state(preexisting):
    from nexent.core.agents.sandbox.run_state import SandboxRunState

    root = SimpleNamespace(_retain_workspace=preexisting)
    state = SandboxRunState(root)
    pending = Mock(reconciling=False)
    state._pending["original"] = pending
    with state.reserve():
        state.freeze()
        assert not state.reconcile_pending("original", lambda _: "committed")
    assert state.pending is pending
    assert not state.reconcile_pending("original", lambda _: "unknown")
    pending.release_reconciled.assert_not_called()
    assert state.reconcile_pending("original", lambda _: "partial") == (pending, "partial")
    pending.release_reconciled.assert_called_once_with()
    assert root._retain_workspace is preexisting
    assert state.pending is None
    with state.reserve():
        state.close()
    assert root._retain_workspace


def test_independent_task_kernels_overlap_but_exclude_workspace_operations():
    from nexent.core.agents.sandbox.run_state import SandboxRunState

    state = SandboxRunState(SimpleNamespace(_retain_workspace=False), parallel_python=True)
    state.pin_generation(("sandbox", "started"))

    def kernel(key, execute):
        lease = object.__new__(execution._JupyterKernelLease)
        lease._task_state, lease._validate_task = state, Mock()
        lease.kernel_id, lease.run_code_raise_errors = key, execute
        return lease

    def right(code):
        for write in (False, True):
            with pytest.raises(RuntimeError, match="busy"), state.reserve(write=write):
                pytest.fail("workspace access while Python is active")
        return 42

    sibling = kernel("right", right)

    def left(code):
        with pytest.raises(RuntimeError, match="busy"):
            kernel("left", Mock())(code)
        return sibling(code)

    assert kernel("left", left)("[0, None]") == 42
    with state.reserve(write=True), pytest.raises(RuntimeError, match="busy"):
        sibling("42")
    state.close()
    assert not state.root._retain_workspace
    with pytest.raises(RuntimeError, match="busy"):
        sibling("42")


@pytest.mark.parametrize("parallel", [True, False])
def test_only_current_python_callback_may_borrow_writer(parallel):
    from contextvars import Context
    from threading import Lock

    from nexent.core.agents.sandbox.run_state import SandboxRunState

    state = SandboxRunState(SimpleNamespace(_retain_workspace=False), parallel_python=parallel)
    state.pin_generation("first")
    bridge = object.__new__(execution._ToolBridge)
    bridge._context_lock, bridge._closed, bridge._execution_contexts = Lock(), False, {}
    kernel = object.__new__(execution._JupyterKernelLease)
    kernel._task_state, kernel._validate_task = state, Mock()
    kernel._nexent_tool_bridge = bridge
    kernel.kernel_id = "child"

    def skill():
        with state.reserve(write=True):
            with pytest.raises(RuntimeError), state.reserve(write=True):
                pytest.fail("concurrent writer admitted")
            return 42

    def submit(code):
        if code == "invoke":
            with pytest.raises(RuntimeError):
                Context().run(skill)
            return bridge._invoke_tool({"tool": "run_skill_script", "execution_id": next(iter(bridge._execution_contexts))})

    bridge.register({"run_skill_script": skill})
    kernel.run_code_raise_errors = submit
    assert execution._execute_with_tool_context(kernel, "invoke") == 42
    assert not bridge._execution_contexts and not state.root._retain_workspace
    assert skill() == 42


def test_stalled_docker_read_is_interrupted_and_retained(resources, mocker):
    import socket

    owner = Mock()
    api = owner.container.client.api
    api.exec_create.return_value = {"Id": "stalled"}
    lease = execution.SandboxEnvironmentLease(owner, ("shared", "started"), Mock(), Mock(), None)
    lease.task_workspace = resources.workspace_mapping
    lease.cancellation_scope = RunCancellationScope()
    runner = execution.SandboxSkillScriptRunner(owner, workspace_mapping=resources.workspace_mapping,
                                                environment_lease=lease)
    left, right = socket.socketpair()
    with left, right:
        left.settimeout(3)
        api.exec_start.return_value = left
        mocker.patch.object(execution, "_TASK_EXEC_GRACE", 0.05, create=True)

        def stalled(sock):
            lease.cancellation_scope.cancel()
            assert right.recv(1) == b"0"
            assert sock.recv(1) == b""
            return []

        mocker.patch.object(execution, "_docker_frames", stalled)
        with pytest.raises(TimeoutError, match="transport"):
            runner._run_script_process(["python", "script.py"])
    assert runner.execution_pending
    assert "stalled" in lease._pending_docker_execs
    api.exec_start.assert_called_once()


@pytest.mark.parametrize("online", [False, True])
def test_shared_skill_uses_trusted_network_and_isolated_pnpm_store(resources, online):
    mapping = resources.workspace_mapping
    lease = Mock(task_workspace=mapping)
    runner = execution.SandboxSkillScriptRunner(Mock(_nexent_backend="docker"), workspace_mapping=mapping, network_enabled=online,
                                                environment_lease=lease)
    runner._stage_skill = Mock(return_value=("skills/run.sh", "run.sh"))
    runner._ensure_output_directory = Mock()
    runner._ensure_network_pnpm_store = Mock()
    runner._run_script_process = Mock(return_value=SimpleNamespace(exit_code=0, output=(b"ok", b"")))
    runner(manager=Mock(), skill_name="example", script_path="run.sh", params="", tenant_id="t",
           working_directory=None)
    env = runner._run_script_process.call_args.kwargs["environment"]
    expected = str(mapping.container_root / "tmp/pnpm-store") if online else "/opt/nexent/pnpm-store"
    assert env["PNPM_CONFIG_STORE_DIR"] == env["npm_config_store_dir"] == expected
    assert env["NEXENT_TASK_NETWORK"] == ("online" if online else "offline")
    runner._ensure_network_pnpm_store.assert_not_called()


def test_guard_refuses_untrusted_identity_or_paths(mocker):
    import ctypes

    launcher = task_guard.launcher
    with pytest.raises(PermissionError):
        launcher.check_support(1000, 2)
    with pytest.raises(ValueError):
        launcher.run_parts("/mnt/nexent/workdir/user/" + "a" * 32, "b" * 32)
    fs = mocker.patch.object(launcher, "os")
    fs.fstat.return_value = SimpleNamespace(st_uid=0, st_mode=0o777)
    with pytest.raises(PermissionError):
        launcher._protected(10)
    mocker.patch.object(launcher, "sys", platform="linux")
    with pytest.raises(PermissionError, match="platform"):
        launcher.check_identity()
    fs.uname.return_value.machine = "x86_64"
    fs.getresuid.return_value = (0, 1000, 1000)
    with pytest.raises(PermissionError, match="identity"):
        launcher.check_identity()
    fs.getresuid.return_value = (1000,) * 3
    mocker.patch.object(ctypes, "CDLL").return_value.prctl.return_value = 0

    mocker.patch.object(launcher, "open", mock_open(read_data="CapEff: 01\n"), create=True)
    with pytest.raises(PermissionError, match="Privileged"):
        launcher.check_identity()


def test_docker_control_message_handles_partial_write_and_rejects_no_progress():
    import socket

    partial = SimpleNamespace(write=Mock(side_effect=[1, 1, 0]))
    execution._docker_send(partial, b"ok")
    assert bytes(partial.write.call_args.args[0]) == b"k"
    with pytest.raises(OSError):
        execution._docker_send(partial, b"0")
    left, right = socket.socketpair()
    with left, right, left.makefile("rb", buffering=0) as stream:
        execution._docker_send(stream, b"0")
        right.settimeout(1)
        assert right.recv(1) == b"0"


def test_guarded_docker_script_journals_until_verified_exit(resources, mocker):
    owner = Mock()
    api = owner.container.client.api
    api.exec_create.return_value = {"Id": "owned"}
    api.exec_inspect.return_value = {"ID": "owned", "ContainerID": "shared", "Running": False, "ExitCode": 0}
    lease = execution.SandboxEnvironmentLease(owner, ("shared", "started"), Mock(), Mock(), None)
    lease.task_workspace, lease.cancellation_scope = resources.workspace_mapping, RunCancellationScope()
    lease.docker_references, lease.assert_docker_generation = Mock(), Mock()
    runner = execution.SandboxSkillScriptRunner(owner, workspace_mapping=resources.workspace_mapping,
                                                environment_lease=lease)
    frames = mocker.patch("docker.utils.socket.frames_iter", return_value=[(1, b"result"), (2, b"log")])
    result = runner._run_script_process(["python", "script.py"])
    assert result.output == (b"result", b"log")
    lease.docker_references.add.assert_called_once_with(lease.generation, "exec", "owned")
    lease.docker_references.finish.assert_called_once_with("owned")
    assert not runner.execution_pending
    frames.return_value = [(1, b"x" * (16 * 1024 * 1024 + 1))]
    with pytest.raises(RuntimeError, match="bounded"):
        runner._run_script_process(["python", "script.py"])
    assert runner.execution_pending and lease.docker_references.finish.call_count == 1


def test_shared_skill_requires_mapping_and_cancellation_scope(resources):
    lease = SimpleNamespace(task_workspace=resources.workspace_mapping, cancellation_scope=None)
    with pytest.raises(PermissionError, match="workspace"):
        execution.SandboxSkillScriptRunner(Mock(), environment_lease=lease)
    runner = execution.SandboxSkillScriptRunner(Mock(), workspace_mapping=resources.workspace_mapping,
                                                environment_lease=lease)
    with pytest.raises(PermissionError, match="cancellation"):
        runner._run_script_process(["python"])


@pytest.mark.parametrize("exit_code", [0, -9])
def test_supervisor_reaps_even_when_group_already_exited(mocker, exit_code):
    fs = mocker.patch.object(task_guard, "os")
    mocker.patch.object(task_guard, "signal")
    fs.killpg.side_effect = ProcessLookupError()
    mocker.patch.object(task_guard.select, "select", return_value=([], [], []))
    child = mocker.patch.object(task_guard.subprocess, "Popen").return_value
    child.stdin, child.returncode = None, exit_code
    assert task_guard.supervise(["python"], 1) == (137 if exit_code else 0)
    child.wait.assert_called_once()
    mocker.patch.object(task_guard.select, "select", return_value=([0], [], []))
    assert task_guard.supervise(["python"], 1) == 130


@pytest.mark.parametrize("backend", ["docker", "kubernetes"])
@pytest.mark.parametrize("restricted", [False, True])
def test_task_kernel_request_survives_replacement_and_rejects_wrong_policy(resources, mocker, backend, restricted):
    config = resources.sandbox_config
    config.level = execution.SandboxLevel(backend)
    config.callback_endpoint = "http://callback:5001/invoke"
    config.network_disabled = restricted
    config.network_proxy = Mock() if restricted else None
    env = SimpleNamespace(task_workspace=resources.workspace_mapping)
    bridge = mocker.patch.object(execution, "_ToolBridge").return_value
    bridge.port, bridge._endpoint = 5002, None
    owner = Mock(host="localhost", port=8080, installed_packages=[], _nexent_backend=backend)
    post = owner.tls_client.http.post
    post.return_value.status_code = 201
    post.return_value.json.return_value = {"id": "one"}
    with execution._launch_task_kernel(config, env, Mock(), True):
        kernel = execution._JupyterKernelLease(owner, Mock())
    assert execution._task_launch.get() is None
    kernel._create_kernel()
    assert post.call_count == 2 and post.call_args_list[0] == post.call_args_list[1]
    request = post.call_args.kwargs["json"]
    assert request["name"] == "nexent-task"
    expected = dict(root=str(env.task_workspace.container_root), network_enabled=not restricted,
                    callback_port=5002 if backend == "docker" else 5001)
    if restricted:
        expected["restricted"] = True
    assert json.loads(request["env"]["KERNEL_NEXENT_TASK"]) == expected
    kernel._task_network_enabled = not restricted
    kernel._task_restricted = restricted
    kernel._nexent_tool_bridge = SimpleNamespace(port=expected["callback_port"])
    kernel.run_code_raise_errors = Mock()
    kernel._confine_task(env.task_workspace)
    code = kernel.run_code_raise_errors.call_args.args[0]
    with pytest.raises(PermissionError):
        exec(code, {})
    mocker.patch.object(task_guard.sys, "_nexent_task_policy", expected, create=True)
    exec(code, {})


def test_callback_allocation_is_released_when_start_fails(resources, mocker):
    bridge = mocker.patch.object(execution, "_ToolBridge").return_value
    bridge.port, bridge._endpoint = None, None
    env = SimpleNamespace(task_workspace=resources.workspace_mapping)
    with pytest.raises(PermissionError, match="callback"):
        with execution._launch_task_kernel(resources.sandbox_config, env, Mock(), True):
            pytest.fail("invalid callback must prevent startup")
    bridge.close.assert_called_once_with()


@pytest.mark.parametrize("online", [True, False])
def test_image_confines_before_ipykernel_initialization(tmp_path, mocker, online):
    import os
    import site
    import sys

    (tmp_path / "tmp").mkdir()
    (tmp_path / "outputs").mkdir()
    connection = tmp_path / "gateway.json"
    connection.write_bytes(b"{}")
    policy = dict(root=str(tmp_path), network_enabled=online, callback_port=None)
    mocker.patch.dict(os.environ, KERNEL_NEXENT_TASK=json.dumps(policy))
    mocker.patch.object(sys, "path", sys.path[:])
    mocker.patch.object(sys, "_nexent_task_policy", None, create=True)
    mocker.patch.object(site, "USER_BASE", "old")
    mocker.patch.object(site, "USER_SITE", "old")
    mocker.patch.object(task_guard.os, "chdir")
    guard = mocker.patch.object(task_guard, "confine")
    app = Mock()
    mocker.patch.dict(sys.modules, {"ipykernel.kernelapp": SimpleNamespace(IPKernelApp=app)})
    def instance():
        guard.assert_called_once_with(**policy)
        return app

    app.instance.side_effect = instance
    task_guard.start_kernel(connection)
    assert sys._nexent_task_policy == policy
    argv = app.initialize.call_args.args[0]
    assert argv[1].startswith(os.environ["HOME"]) and "--HistoryManager.enabled=False" in argv
    assert not os.path.exists(argv[1])
    app.start.assert_called_once_with()
    if online:
        assert sys.path[0] == site.getusersitepackages()
        assert os.environ["PYTHONUSERBASE"] == str(tmp_path) + "/tmp/python-user"
        magic = app.shell.register_magic_function.call_args.args[0]
        run = mocker.patch.object(task_guard.subprocess, "run")
        magic('install --user "my package.whl"')
        assert run.call_args.args[0] == [sys.executable, "-m", "pip", "install", "--user", "my package.whl"]
        run.return_value.check_returncode.assert_called_once_with()
    else:
        app.shell.register_magic_function.assert_not_called()
