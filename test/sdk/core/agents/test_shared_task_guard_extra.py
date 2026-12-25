# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Extra coverage for the shared-task sandbox guards added by #4680.

Targets the fail-closed branches that the happy-path suite does not reach:
interrupt fallback, bounded output, guarded no-container dispatch, unguarded
timeout/pnpm wrapping, and reserved-bridge reuse.
"""

from concurrent.futures import CancelledError
from contextlib import ExitStack
from contextvars import Context
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from nexent.core.agents.resources.workspace import SandboxWorkspace
from nexent.core.agents.sandbox import execution
from nexent.core.agents.sandbox.run_state import SandboxRunState, callback_owner, python_owner
from nexent.core.concurrency.cancellation import RunCancellationScope


@pytest.fixture
def mapping(tmp_path):
    from pathlib import PurePosixPath
    run = "b" * 32
    return SandboxWorkspace(tmp_path / "user" / run, PurePosixPath("/mnt/nexent/workdir/user") / run)


def make_runner(mapping, *, container="present", network=False, workspace_path=None):
    owner = SimpleNamespace(
        container=Mock() if container == "present" else None,
        _nexent_backend="docker",
    )
    lease = execution.SandboxEnvironmentLease(owner, ("shared", "started"), Mock(), Mock(), None)
    lease.task_workspace = mapping
    lease.cancellation_scope = RunCancellationScope()
    runner = execution.SandboxSkillScriptRunner(
        owner, workspace_mapping=mapping, environment_lease=lease,
        network_enabled=network, workspace_path=workspace_path,
    )
    return runner, lease, owner


@pytest.mark.parametrize("parallel", [True, False])
def test_cancelled_kernel_retains_workspace_when_callback_finishes_late(parallel):
    state = SandboxRunState(SimpleNamespace(_retain_workspace=False), parallel_python=parallel)
    state.pin_generation("first")
    owner = object()
    callback = Context()
    callback.run(callback_owner.set, owner)

    # Keep the callback's reservation open until the kernel has unwound.
    with ExitStack() as pending:
        token = python_owner.set(owner)
        try:
            with pytest.raises(CancelledError), state.reserve_python("child"):
                callback.run(pending.enter_context, state.reserve(write=True))
                raise CancelledError()
        finally:
            python_owner.reset(token)
        assert state.root._retain_workspace

    with pytest.raises(RuntimeError, match="busy or retained"), state.reserve_python("next"):
        pytest.fail("Late callback completion must not reopen the workspace")


def test_read_task_exec_interrupt_falls_back_to_close_when_shutdown_fails(mapping, mocker):
    import socket as socket_mod
    import threading

    runner, lease, owner = make_runner(mapping)
    api = owner.container.client.api
    stream = Mock()
    stream._sock = Mock()
    stream._sock.shutdown.side_effect = OSError("not a socket")
    api.exec_start.return_value = stream
    # Fire interrupt() deterministically instead of racing a real timer.
    captured = {}

    class FakeTimer:
        def __init__(self, interval, fn):
            captured.setdefault("fns", []).append(fn)

        def start(self):
            pass

        def cancel(self):
            pass

    mocker.patch.object(execution.threading, "Timer", FakeTimer)

    def frames(sock):
        # Drive the deadline interrupt while the read is parked.
        captured["fns"][0]()
        return []

    mocker.patch.object(execution, "_docker_frames", frames)
    with pytest.raises(TimeoutError, match="transport"):
        runner._read_task_exec(api, "exec-1", lease.cancellation_scope)
    stream._sock.shutdown.assert_called_once_with(socket_mod.SHUT_RDWR)
    stream.close.assert_called()


def test_read_task_exec_rejects_output_over_the_bounded_response(mapping, mocker):
    runner, lease, owner = make_runner(mapping)
    api = owner.container.client.api
    stream = api.exec_start.return_value
    chunk = b"x" * (9 * 1024 * 1024)

    def frames(sock):
        yield chunk, None
        yield chunk, None

    mocker.patch.object(execution, "_docker_frames", frames)
    with pytest.raises(RuntimeError, match="bounded response"):
        runner._read_task_exec(api, "exec-1", lease.cancellation_scope)
    stream.close.assert_called_once()


def test_guarded_dispatch_without_container_marks_stop_on_cancel(mapping, mocker):
    runner, lease, owner = make_runner(mapping, container=None)
    runner._container = None
    exec_run = mocker.patch.object(runner, "_execute_process", return_value=SimpleNamespace(exit_code=0, output=b""))
    check = Mock()
    runner._run_script_process(["python", "x.py"], check_cancelled=check)
    check.assert_called_once()
    assert exec_run.call_args.kwargs["stop_on_cancel"] is True
    assert "/usr/local/libexec/nexent/task_guard.py" in exec_run.call_args.args[0]


@pytest.mark.parametrize("online", [False, True])
def test_unguarded_skill_wraps_timeout_and_resolves_pnpm_store(mapping, mocker, online):
    owner = SimpleNamespace(container=Mock(), _nexent_backend="docker")
    runner = execution.SandboxSkillScriptRunner(owner, workspace_path="/ws", network_enabled=online)
    runner._stage_skill = Mock(return_value=("/ws/skills/run.sh", "run.sh"))
    runner._ensure_output_directory = Mock()
    runner._resolve_network_pnpm_store = Mock(return_value="/tmp/store")
    runner._ensure_network_pnpm_store = Mock()
    run = mocker.patch.object(runner, "_run_script_process", return_value=SimpleNamespace(exit_code=0, output=(b"ok", b"")))
    runner(manager=Mock(), skill_name="example", script_path="run.sh", params="", tenant_id="t",
           working_directory=None)
    command = run.call_args.args[0]
    assert command[:3] == ["timeout", "--signal=KILL", str(runner._timeout_seconds)]
    env = run.call_args.kwargs["environment"]
    if online:
        runner._resolve_network_pnpm_store.assert_called_once_with("/ws")
        assert env["PNPM_CONFIG_STORE_DIR"] == "/tmp/store"
    else:
        assert env["PNPM_CONFIG_STORE_DIR"] == execution.SANDBOX_PNPM_STORE_SOURCE


def test_unguarded_online_bash_seeds_the_network_pnpm_store(mapping, mocker):
    owner = SimpleNamespace(container=Mock(), _nexent_backend="docker")
    runner = execution.SandboxSkillScriptRunner(owner, workspace_path="/ws", network_enabled=True)
    runner._stage_skill = Mock(return_value=("/ws/skills/run.sh", "run.sh"))
    runner._ensure_output_directory = Mock()
    runner._resolve_network_pnpm_store = Mock(return_value="/tmp/store")
    seed = mocker.patch.object(runner, "_ensure_network_pnpm_store")
    mocker.patch.object(runner, "_run_script_process", return_value=SimpleNamespace(exit_code=0, output=(b"ok", b"")))
    runner(manager=Mock(), skill_name="example", script_path="run.sh", params="", tenant_id="t",
           working_directory=None)
    seed.assert_called_once_with("/ws")


def test_install_host_tool_bridge_reuses_the_reserved_task_bridge(mocker):
    bridge = mocker.patch.object(execution, "_ToolBridge").return_value
    executor = SimpleNamespace(send_tools=Mock(), cleanup=Mock(), _nexent_backend="docker")
    token = execution._task_launch.set(({"root": "/ws"}, bridge))
    try:
        result = execution._install_host_tool_bridge(executor, Mock())
    finally:
        execution._task_launch.reset(token)
    assert result is executor
    assert executor._nexent_tool_bridge is bridge
    execution._ToolBridge.assert_not_called()