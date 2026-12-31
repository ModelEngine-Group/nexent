# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Run-owned Skill dispatch fails closed without a protected backend."""

from concurrent.futures import CancelledError
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from nexent.core.agents.contracts.config import ToolConfig
from nexent.core.agents.resources.provider import AgentResources
from nexent.core.agents.sandbox import execution as sandbox
from nexent.core.agents.sandbox.run_session import RunSandboxSession
from nexent.core.concurrency.cancellation import RunTerminated
from nexent.core.utils.observer import MessageObserver


def test_unbound_agent_skill_stops_before_loaded_manager_can_execute(mocker):
    resources = AgentResources(MessageObserver(), [], Event())
    tool = resources.create_tool(ToolConfig(
        class_name="RunSkillScriptTool", name="run_skill_script", source="builtin",
        params={"authorized_skill_names": ["fixture"]},
    ))
    load_manager = mocker.patch.object(tool, "_get_skill_manager")
    with pytest.raises(PermissionError, match="authorized sandbox execution backend"):
        tool.execute("fixture", "sample.py", raise_execution_errors=True)
    load_manager.assert_not_called()


def docker_runner(validate):
    api = Mock()
    api.exec_create.return_value = {"Id": "owned-exec"}
    owner = SimpleNamespace(
        _nexent_backend="docker",
        container=SimpleNamespace(id="owned-container", client=SimpleNamespace(api=api)),
    )
    release = Mock()
    lease = sandbox.SandboxEnvironmentLease(owner, ("owned-container", "started"), validate, release, None)
    return sandbox.SandboxSkillScriptRunner(owner, environment_lease=lease), api, lease, release


def test_docker_cancellation_after_exec_create_never_starts_the_process():
    runner, api, lease, release = docker_runner(Mock(side_effect=[None, CancelledError("cancelled")]))
    with pytest.raises(CancelledError):
        runner._run_script_process(["true"], user="sandbox")
    api.exec_create.assert_called_once_with("owned-container", ["true"], user="sandbox")
    api.exec_start.assert_not_called()
    lease.close()
    release.assert_called_once_with(lease)


def test_docker_script_disconnect_retains_reference_until_exit_is_observed(mocker):
    runner, api, lease, release = docker_runner(Mock())
    api.exec_start.side_effect = OSError("output stream disconnected")

    def close_in_flight(_interval):
        lease.close()
        release.assert_not_called()

    api.exec_inspect.side_effect = [
        {"Running": True, "ExitCode": None},
        {"Running": False, "ExitCode": 0},
    ]
    mocker.patch.object(sandbox.time, "sleep", side_effect=close_in_flight)
    with pytest.raises(OSError, match="output stream disconnected"):
        runner._run_script_process(["true"], user="sandbox", demux=True)

    assert api.exec_inspect.call_args_list == [mocker.call("owned-exec"), mocker.call("owned-exec")]
    release.assert_called_once_with(lease)


@pytest.fixture
def script_resources(tmp_path, mocker):
    config = sandbox.SandboxConfig(level=sandbox.SandboxLevel.DOCKER, scope=sandbox.SandboxScope.SESSION)
    resources = AgentResources(MessageObserver(), [], Event(), sandbox_config=config, workspace_path=str(tmp_path))
    pool = sandbox.SandboxPoolManager()
    mocker.patch.object(sandbox.SandboxPoolManager, "get_instance", return_value=pool)
    push = mocker.patch.object(resources, "_push_file_workspace_to_sandbox")
    yield resources, pool, push
    resources._cleanup_sandbox()


def test_script_first_session_checks_generation_and_releases_both_references(script_resources, mocker):
    resources, pool, push = script_resources
    container = Mock(id="session", status="running", attrs={"State": {"StartedAt": "initial"}})
    container.exec_run.return_value.exit_code = 0
    owner = SimpleNamespace(
        container=container, _nexent_backend="docker", cleanup=Mock(), base_url="https://fixture",
        _nexent_sandbox_config=resources.sandbox_config,
    )
    group = sandbox._SessionDockerContainerGroup(owner)
    build = mocker.patch.object(pool, "_build_docker_executor", return_value=group)
    kernel = mocker.patch.object(sandbox, "_DockerKernelLease")
    session = resources._run_sandbox_session()
    config = resources.sandbox_config
    runner = resources._get_sandbox_script_runner(session, True, False)
    assert runner.available and runner.execution_backend == "docker"
    assert resources._sandbox_containers() == [container]
    assert resources._get_sandbox_script_runner(session, True, False) is runner
    assert session.hold(config, sandbox.logger, cancellation_scope=None, host_tools_exist=True) is session.session
    assert len(pool._environment_leases) == 2
    build.assert_called_once()
    assert build.call_args.kwargs["environment_only"]
    kernel.assert_not_called()
    push.assert_called_once_with(containers=[container])
    container.attrs["State"]["StartedAt"] = "restarted"
    with pytest.raises(sandbox.SandboxGenerationChangedError):
        resources._get_sandbox_script_runner(session, True, False)
    container.attrs["State"]["StartedAt"] = "initial"
    resources._cleanup_sandbox()
    assert not pool._environment_leases
    assert resources._sandbox_containers() == []
    assert resources._sandbox_script_runner is None
    owner.cleanup.assert_called_once_with()
    with pytest.raises(CancelledError, match="closed"):
        session.hold(config, sandbox.logger, cancellation_scope=None, host_tools_exist=False)
    with pytest.raises(CancelledError, match="closed"):
        session.retain_owner_of(SimpleNamespace(_nexent_session_container_group=group))


def test_waiting_session_cancellation_does_not_acquire_or_unlock_another_borrower(script_resources, mocker):
    resources, pool, _ = script_resources
    acquire = mocker.patch.object(pool, "acquire_environment")
    session = RunSandboxSession()
    scope = sandbox.RunCancellationScope()
    scope.cancel()
    with session._lock:
        with pytest.raises(CancelledError, match="acquisition cancelled"):
            session.hold(resources.sandbox_config, sandbox.logger, cancellation_scope=scope, host_tools_exist=False)
        assert session._lock.locked()
    acquire.assert_not_called()


def test_script_backend_requires_an_open_authorized_workspace(script_resources, mocker):
    resources, pool, push = script_resources
    acquire = mocker.patch.object(pool, "acquire_environment")
    resources.sandbox_config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.KUBERNETES, scope=sandbox.SandboxScope.SYSTEM,
    )
    with pytest.raises(sandbox.SandboxBackendUnavailableError, match="authorized workspace"):
        resources._get_sandbox_script_runner(None, False, False)
    resources.workspace_mapping = SimpleNamespace(container_root="/workspace")
    resources.sandbox_config.workspace_access = Mock()
    resources._resources_closed = True
    with pytest.raises(RunTerminated, match="closed"):
        resources._get_sandbox_script_runner(None, False, False)
    resources.workspace_path = None
    with pytest.raises(sandbox.SandboxBackendUnavailableError, match="isolated run workspace"):
        resources._get_sandbox_script_runner(None, False, False)
    acquire.assert_not_called()
    push.assert_not_called()


def test_kubernetes_script_uses_the_environment_without_creating_a_kernel(script_resources, mocker):
    resources, pool, push = script_resources
    resources.sandbox_config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.KUBERNETES, scope=sandbox.SandboxScope.SYSTEM, workspace_access=Mock(),
    )
    resources.workspace_mapping = SimpleNamespace(container_root="/workspace")
    connection = SimpleNamespace(
        _nexent_backend="kubernetes", backend=Mock(), owner=Mock(), profile=Mock(), generation="pod-1",
    )
    release = Mock()
    lease = sandbox.SandboxEnvironmentLease(connection, "pod-1", Mock(), release, None)
    borrow = mocker.patch.object(pool, "acquire_environment", return_value=lease)
    kernel = mocker.patch.object(pool, "acquire")
    runner = resources._get_sandbox_script_runner(None, False, False)
    assert runner.available and runner.execution_backend == "kubernetes"
    assert runner._process.generation == "pod-1"
    push.assert_called_once_with()
    borrow.assert_called_once()
    kernel.assert_not_called()
    mocker.patch.object(runner, "cleanup")
    resources._cleanup_sandbox()
    release.assert_called_once_with(lease)


@pytest.mark.parametrize("cancel_during_push", [True, False])
def test_script_runner_activation_does_not_publish_partial_state(script_resources, mocker, cancel_during_push):
    resources, pool, push = script_resources
    owner = SimpleNamespace(container=Mock(id="shared"), _nexent_backend="docker")
    release = Mock()
    lease = sandbox.SandboxEnvironmentLease(owner, ("shared", "run"), Mock(), release, None)
    mocker.patch.object(pool, "acquire_environment", return_value=lease)
    if cancel_during_push:
        push.side_effect = lambda **kwargs: resources.stop_event.set()
        with pytest.raises(CancelledError):
            resources._get_sandbox_script_runner(None, False, True)
        assert resources._sandbox_script_runner is None
        assert resources._sandbox_script_environment is None
        assert not resources._sandbox_skill_runners
    else:
        resources.agent = SimpleNamespace(python_executor=owner)
        runner = resources._get_sandbox_script_runner(None, False, True)
        assert runner.available
        push.assert_not_called()
        resources.agent = None
        resources._cleanup_sandbox()
    release.assert_called_once_with(lease)


@pytest.mark.parametrize("exit_code", [0, 17])
def test_confirmed_script_exit_preserves_output_and_releases_execution(exit_code):
    runner, api, lease, release = docker_runner(Mock())
    api.exec_start.return_value = (b"report", b"diagnostic")
    api.exec_inspect.return_value = {"Running": False, "ExitCode": exit_code}
    check = Mock()
    result = runner._run_script_process(["script"], user="sandbox", demux=True, check_cancelled=check)
    check.assert_called_once_with()
    api.exec_start.assert_called_once_with("owned-exec", demux=True)
    assert (result.exit_code, result.output) == (exit_code, (b"report", b"diagnostic"))
    release.assert_not_called()
    lease.close()
    release.assert_called_once_with(lease)


def test_cancel_before_script_dispatch_releases_execution():
    runner, api, lease, release = docker_runner(Mock())
    with pytest.raises(CancelledError):
        runner._run_script_process(["script"], check_cancelled=Mock(side_effect=CancelledError))
    api.exec_start.assert_not_called()
    lease.close()
    release.assert_called_once_with(lease)


@pytest.mark.parametrize("eventual_exit", [True, False])
def test_unknown_exit_is_not_success_and_only_confirmed_exit_releases_owner(mocker, eventual_exit):
    runner, api, lease, release = docker_runner(Mock())
    states = [{"Running": False, "ExitCode": None}, OSError("inspection unavailable")]
    if eventual_exit:
        states.append({"Running": False, "ExitCode": 1})
    api.exec_inspect.side_effect = states
    clock = SimpleNamespace(monotonic=Mock(return_value=0), sleep=Mock())
    mocker.patch.object(sandbox, "time", clock)

    def poll(_seconds):
        lease.close()
        release.assert_not_called()
        clock.monotonic.return_value += 1 if eventual_exit else 400

    clock.sleep.side_effect = poll
    with pytest.raises(RuntimeError, match="exit has not been confirmed"):
        runner._run_script_process(["script"])
    if eventual_exit:
        release.assert_called_once_with(lease)
    else:
        release.assert_not_called()
    api.exec_start.assert_called_once()
