# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Environment-only acquisition and protection for shared sandbox resources."""

from concurrent.futures import CancelledError, ThreadPoolExecutor
from dataclasses import replace
from logging import getLogger
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from nexent.core.agents.sandbox import execution as sandbox
from nexent.core.agents.sandbox_contracts import (
    SandboxBackendUnavailableError,
    SandboxGenerationChangedError,
)

LOGGER = getLogger(__name__)


@pytest.fixture
def docker_owner(mocker):
    pool = sandbox.SandboxPoolManager()
    config = sandbox.SandboxConfig(level=sandbox.SandboxLevel.DOCKER, scope=sandbox.SandboxScope.SYSTEM)
    container = Mock(id="fixture-id", status="running", attrs={"State": {"StartedAt": "test-generation"}})
    owner = SimpleNamespace(
        container=container, base_url="https://fixture", _nexent_sandbox_config=config, cleanup=Mock(),
    )
    mocker.patch.object(pool, "_recover_docker_container", return_value=None)
    mocker.patch.object(pool, "_remove_stale_docker_containers")
    build = mocker.patch.object(pool, "_build_executor", return_value=owner)
    new_kernel = mocker.patch.object(sandbox, "_DockerKernelLease")
    return pool, config, owner, build, new_kernel


def test_system_environment_is_initialized_once_without_a_kernel(docker_owner):
    pool, config, owner, build, new_kernel = docker_owner
    barrier = Barrier(2)

    def borrow():
        barrier.wait(timeout=5)
        return pool.acquire_environment(config, LOGGER)

    with ThreadPoolExecutor(max_workers=2) as threads:
        left, right = threads.submit(borrow), threads.submit(borrow)
        with left.result(timeout=5) as first, right.result(timeout=5) as second:
            assert first.connection is second.connection is owner
            assert first.generation == ("fixture-id", "test-generation")

    build.assert_called_once()
    new_kernel.assert_not_called()
    owner.cleanup.assert_not_called()
    with pytest.raises(RuntimeError, match="closed"):
        _ = first.connection


def test_system_environment_protects_owner_when_kernel_is_released_immediately(docker_owner, mocker):
    pool, config, owner, _, _ = docker_owner
    kernel = Mock(container=owner.container, _nexent_backend="docker")
    destroy = mocker.patch.object(pool, "_destroy_executor")
    with pool.acquire_environment(config, LOGGER) as borrowed:
        pool._lease_owners[id(kernel)] = owner
        pool._in_use[id(kernel)] = config.docker_image
        pool.release_immediate(kernel, LOGGER)
        assert borrowed.connection is owner
    destroy.assert_called_once_with(kernel, LOGGER)


def test_system_restart_rejects_borrowed_generation(docker_owner):
    pool, config, owner, _, _ = docker_owner
    with pool.acquire_environment(config, LOGGER) as borrowed:
        owner.container.attrs["State"]["StartedAt"] = "restarted"
        with pytest.raises(SandboxGenerationChangedError):
            _ = borrowed.connection


def test_system_does_not_replace_a_stopped_owner_with_active_environment_lease(docker_owner, mocker):
    pool, config, owner, build, _ = docker_owner
    destroy = mocker.patch.object(pool, "_destroy_executor")
    with pool.acquire_environment(config, LOGGER) as valid:
        owner.container.status = "exited"
        with pytest.raises(SandboxGenerationChangedError, match="no running generation"):
            _ = valid.connection
        with pytest.raises(RuntimeError, match="active environment leases"):
            pool.acquire_environment(config, LOGGER)
        build.assert_called_once()
        destroy.assert_not_called()


@pytest.mark.parametrize("level", [sandbox.SandboxLevel.DOCKER, sandbox.SandboxLevel.KUBERNETES])
def test_system_environment_rejects_session_holder_before_startup(docker_owner, level):
    pool, original, _, build, _ = docker_owner
    config = replace(original, level=level)
    with pytest.raises(ValueError, match="does not accept"):
        pool.acquire_environment(config, LOGGER, session=sandbox.SandboxSession())
    build.assert_not_called()


def test_system_reuse_rejects_conflicting_protected_configuration(docker_owner):
    pool, config, owner, build, _ = docker_owner
    with pool.acquire_environment(config, LOGGER), pytest.raises(RuntimeError, match="does not match"):
        pool.acquire_environment(replace(config, network_disabled=False), LOGGER)
    build.assert_called_once()
    owner.cleanup.assert_not_called()


def test_policy_failure_releases_only_its_environment_reference(docker_owner):
    pool, config, owner, _, _ = docker_owner
    verify = Mock(side_effect=ValueError("policy rejected"))
    with pool.acquire_environment(config, LOGGER) as valid:
        with pytest.raises(ValueError, match="policy rejected"):
            pool.acquire_environment(config, LOGGER, check_policy=verify)
        assert valid.connection is owner
        assert len(pool._environment_leases) == 1
    verify.assert_called_once_with(owner)
    owner.cleanup.assert_not_called()


def test_cancelled_acquisition_never_initializes(docker_owner):
    pool, config, _, build, _ = docker_owner
    scope = sandbox.RunCancellationScope()
    scope.cancel()
    with pytest.raises(CancelledError):
        pool.acquire_environment(config, LOGGER, cancellation_scope=scope)
    build.assert_not_called()


@pytest.mark.parametrize("backend", [sandbox.SandboxLevel.LOCAL, sandbox.SandboxLevel.WASM])
def test_protected_acquisition_never_selects_an_unisolated_backend(backend, docker_owner):
    pool, config, _, build, _ = docker_owner
    with pytest.raises(SandboxBackendUnavailableError):
        pool.acquire_environment(replace(config, level=backend), LOGGER)
    build.assert_not_called()


def test_session_environment_reuse_and_last_reference_cleanup(docker_owner, mocker):
    pool, original, owner, _, new_kernel = docker_owner
    config = replace(original, scope=sandbox.SandboxScope.SESSION)
    owner._nexent_sandbox_config = config
    session = sandbox.SandboxSession()
    group = sandbox._SessionDockerContainerGroup(owner)
    build = mocker.patch.object(pool, "_build_docker_executor", return_value=group)
    with pool.acquire_environment(config, LOGGER, session=session) as first:
        with pool.acquire_environment(config, LOGGER, session=session) as second:
            assert first.connection is second.connection is owner
            assert first.session_container_group is second.session_container_group is group
        owner.cleanup.assert_not_called()
    build.assert_called_once()
    assert build.call_args.kwargs["environment_only"] is True
    new_kernel.assert_not_called()
    first.close()
    owner.cleanup.assert_called_once()


def test_system_generation_changed_during_policy_check_is_rejected(docker_owner):
    pool, config, owner, _, _ = docker_owner

    def change_generation(connection):
        connection.container.attrs["State"]["StartedAt"] = "restarted"

    with pytest.raises(SandboxGenerationChangedError):
        pool.acquire_environment(config, LOGGER, check_policy=change_generation)
    assert not pool._environment_leases
    owner.cleanup.assert_not_called()


def test_session_cancellation_after_create_releases_new_owner(docker_owner, mocker):
    pool, original, owner, _, new_kernel = docker_owner
    config = replace(original, scope=sandbox.SandboxScope.SESSION)
    owner._nexent_sandbox_config = config
    scope = sandbox.RunCancellationScope()

    def create(*args, **kwargs):
        scope.cancel()
        return sandbox._SessionDockerContainerGroup(owner)

    mocker.patch.object(pool, "_build_docker_executor", side_effect=create)
    with pytest.raises(CancelledError):
        pool.acquire_environment(config, LOGGER, cancellation_scope=scope)
    new_kernel.assert_not_called()
    owner.cleanup.assert_called_once()
    assert not pool._environment_leases


def test_concurrent_session_kernel_cleanup_releases_only_its_own_reference(mocker):
    owner = SimpleNamespace(cleanup=Mock())
    group = sandbox._SessionDockerContainerGroup(owner)
    group.acquire()  # An independent environment lease.
    mocker.patch.object(sandbox._DockerKernelLease, "__init__", return_value=None)
    entered, finish = Event(), Event()

    def cleanup():
        entered.set()
        assert finish.wait(timeout=5)

    mocked_cleanup = mocker.patch.object(sandbox._DockerKernelLease, "cleanup", side_effect=cleanup)
    kernel = sandbox._SessionDockerExecutor(group, LOGGER)
    with ThreadPoolExecutor(max_workers=2) as threads:
        first = threads.submit(kernel.cleanup)
        assert entered.wait(timeout=5)
        try:
            threads.submit(kernel.cleanup).result(timeout=2)
        finally:
            finish.set()
        first.result(timeout=5)
    mocked_cleanup.assert_called_once()
    owner.cleanup.assert_not_called()
    group.release()
    owner.cleanup.assert_called_once()


def test_session_kernel_initialization_failure_preserves_environment_reference(mocker):
    owner = SimpleNamespace(cleanup=Mock())
    group = sandbox._SessionDockerContainerGroup(owner)
    group.acquire()
    mocker.patch.object(sandbox._DockerKernelLease, "__init__", side_effect=OSError("gateway unavailable"))

    with pytest.raises(OSError, match="gateway unavailable"):
        sandbox._SessionDockerExecutor(group, LOGGER)

    owner.cleanup.assert_not_called()
    group.release()
    owner.cleanup.assert_called_once()


def test_retained_operations_release_only_after_both_confirm_exit(docker_owner):
    pool, config, owner, _build, _kernel = docker_owner
    scope = sandbox.RunCancellationScope()
    with pool.acquire_environment(config, LOGGER, cancellation_scope=scope) as lease:
        left = lease.retain_execution()
        right = lease.retain_execution()
        scope.cancel()
        with pytest.raises(CancelledError):
            lease.retain_execution()
    assert pool._has_environment_reference(owner)
    left()
    left()
    assert pool._has_environment_reference(owner)
    right()
    assert not pool._has_environment_reference(owner)
    owner.cleanup.assert_not_called()


@pytest.mark.parametrize("scope", [sandbox.SandboxScope.SESSION, sandbox.SandboxScope.SYSTEM])
@pytest.mark.parametrize("confirmation", ["exit", "removed", "restarted", "stopped"])
def test_pool_rechecks_lost_exec_without_replaying_or_releasing_early(docker_owner, mocker, scope, confirmation):
    from docker.errors import NotFound

    pool, original, owner, _, _ = docker_owner
    config = replace(original, scope=scope)
    owner._nexent_sandbox_config = config
    if scope == sandbox.SandboxScope.SESSION:
        mocker.patch.object(pool, "_build_docker_executor", return_value=sandbox._SessionDockerContainerGroup(owner))
    api = owner.container.client.api
    api.exec_create.return_value = {"Id": "lost-exec"}
    api.exec_start.side_effect = OSError("disconnected")
    api.exec_inspect.side_effect = OSError("no response")
    api.inspect_container.side_effect = OSError("offline")
    with pool.acquire_environment(config, LOGGER) as lease:
        runner = sandbox.SandboxSkillScriptRunner(owner, environment_lease=lease)
        clock = SimpleNamespace(monotonic=Mock(side_effect=[0, 500]))
        mocker.patch.object(sandbox, "time", clock)
        with pytest.raises(OSError, match="disconnected"):
            runner._run_script_process(["script"])
    assert pool._has_environment_reference(owner)
    pool._clean_stale(LOGGER)
    assert pool._has_environment_reference(owner)
    api.inspect_container.side_effect = None
    state = {"Status": "running", "StartedAt": "test-generation"}
    api.inspect_container.return_value = {"State": state}
    api.exec_inspect.side_effect = None
    api.exec_inspect.return_value = {"Running": True, "ExitCode": None}
    pool._clean_stale(LOGGER)
    assert pool._has_environment_reference(owner)
    owner.cleanup.assert_not_called()
    if confirmation == "exit":
        api.exec_inspect.return_value = {"Running": False, "ExitCode": 0}
    elif confirmation == "removed":
        api.inspect_container.side_effect = NotFound("container gone")
    elif confirmation == "restarted":
        state["StartedAt"] = "new-generation"
    else:
        state["Status"] = "exited"
    pool._clean_stale(LOGGER)
    pool._clean_stale(LOGGER)
    assert not pool._has_environment_reference(owner)
    api.exec_start.assert_called_once()
    if scope == sandbox.SandboxScope.SESSION:
        owner.cleanup.assert_called_once()
    else:
        owner.cleanup.assert_not_called()


def test_system_retry_reconciles_a_stopped_generation_before_next_pool_sweep(docker_owner, mocker):
    pool, config, owner, build, _ = docker_owner
    with pool.acquire_environment(config, LOGGER) as lease:
        lease.defer_docker_execution("lost-exec", lease.retain_execution())
    owner.container.status = "exited"
    api = owner.container.client.api
    api.exec_inspect.side_effect = OSError("offline")
    api.inspect_container.return_value = {"State": {"Status": "exited"}}
    replacement = SimpleNamespace(
        container=Mock(id="new-id", status="running", attrs={"State": {"StartedAt": "new"}}),
        base_url="https://replacement", _nexent_sandbox_config=config,
    )
    build.return_value = replacement
    destroy = mocker.patch.object(pool, "_destroy_executor")
    with pool.acquire_environment(config, LOGGER) as current:
        assert current.connection is replacement
    api.inspect_container.assert_called_once_with("fixture-id")
    destroy.assert_called_once_with(owner, LOGGER)
    assert not pool._has_environment_reference(owner)


def test_shutdown_reclaims_owned_session_with_unconfirmed_execution(docker_owner, mocker):
    pool, original, owner, _build, _kernel = docker_owner
    config = replace(original, scope=sandbox.SandboxScope.SESSION)
    owner._nexent_sandbox_config = config
    mocker.patch.object(pool, "_build_docker_executor", return_value=sandbox._SessionDockerContainerGroup(owner))
    with pool.acquire_environment(config, LOGGER) as lease:
        finish = lease.retain_execution()
    owner.cleanup.assert_not_called()
    pool.shutdown(LOGGER)
    finish()
    owner.cleanup.assert_called_once()


def test_python_shared_session_checks_policy_before_starting_kernel(docker_owner, mocker):
    pool, original, owner, _build, _kernel = docker_owner
    config = replace(original, scope=sandbox.SandboxScope.SESSION, failure_policy="local")
    owner._nexent_sandbox_config = config
    holder = sandbox.SandboxSession()
    build = mocker.patch.object(
        pool, "_build_docker_executor", return_value=sandbox._SessionDockerContainerGroup(owner),
    )
    start_kernel = mocker.patch.object(pool, "acquire")
    mocker.patch.object(sandbox.SandboxPoolManager, "get_instance", return_value=pool)
    with pool.acquire_environment(config, LOGGER, session=holder) as lease:
        reject = Mock(side_effect=PermissionError("network policy mismatch"))
        with pytest.raises(PermissionError, match="network policy"):
            sandbox.build_python_executor(config, LOGGER, session=holder, check_policy=reject)
        assert lease.connection is owner
    start_kernel.assert_not_called()
    assert build.call_args.args[0].failure_policy == "error"


@pytest.mark.parametrize("generation_changes", [False, True], ids=["current", "restarted"])
def test_python_shared_session_rechecks_generation_after_starting_kernel(docker_owner, mocker, generation_changes):
    pool, original, owner, start, _ = docker_owner
    config = replace(original, scope=sandbox.SandboxScope.SESSION, failure_policy="local")
    owner._nexent_sandbox_config = config
    holder = sandbox.SandboxSession()
    group = sandbox._SessionDockerContainerGroup(owner)
    kernel = SimpleNamespace(
        _nexent_session_container_group=group, cleanup=Mock(side_effect=group.release),
    )

    def start_kernel(config, logger, host_tools_exist, *, session_container_group, cancellation_scope):
        assert config.failure_policy == "error"
        assert session_container_group is group
        group.acquire()
        if generation_changes:
            owner.container.attrs["State"]["StartedAt"] = "restarted"
        return kernel

    start.side_effect = start_kernel
    mocker.patch.object(pool, "_build_docker_executor", return_value=group)
    mocker.patch.object(sandbox.SandboxPoolManager, "get_instance", return_value=pool)
    verify = Mock()
    with pool.acquire_environment(config, LOGGER, session=holder):
        if generation_changes:
            with pytest.raises(SandboxGenerationChangedError):
                sandbox.build_python_executor(config, LOGGER, session=holder, check_policy=verify)
        else:
            assert sandbox.build_python_executor(config, LOGGER, session=holder, check_policy=verify) is kernel
            assert verify.call_count == 3
            kernel.cleanup.assert_not_called()
            sandbox.release_python_executor(kernel, LOGGER)
        kernel.cleanup.assert_called_once()
        owner.cleanup.assert_not_called()
    owner.cleanup.assert_called_once()


def test_session_startup_rolls_back_if_owner_cannot_be_published(docker_owner, mocker):
    pool, original, owner, _, _ = docker_owner
    config = replace(original, scope=sandbox.SandboxScope.SESSION)
    owner._nexent_sandbox_config = config
    holder = sandbox.SandboxSession()
    failed_owner = sandbox._SessionDockerContainerGroup(owner)
    next_owner = SimpleNamespace(**{**vars(owner), "cleanup": Mock()})
    fresh_group = sandbox._SessionDockerContainerGroup(next_owner)
    mocker.patch.object(pool, "_build_docker_executor", side_effect=[failed_owner, fresh_group])
    log = mocker.patch.object(pool, "_log_session_owner", side_effect=[OSError("owner registration failed"), None])

    with pytest.raises(OSError, match="owner registration failed"):
        pool.acquire_environment(config, LOGGER, session=holder)

    owner.cleanup.assert_called_once()
    assert not failed_owner.acquire_if_open()
    with pool.acquire_environment(config, LOGGER, session=holder) as lease:
        assert lease.connection is next_owner
    next_owner.cleanup.assert_called_once()
    assert log.call_count == 2


@pytest.mark.parametrize("scope", [sandbox.SandboxScope.SESSION, sandbox.SandboxScope.SYSTEM])
@pytest.mark.parametrize("field", ["workspace_root", "workspace_volume_name"])
def test_legacy_workspace_mismatch_rejects_owner(scope, field, tmp_path, docker_owner, mocker):
    pool, original, owner, _build, _kernel = docker_owner
    config = replace(original, scope=scope, extra_kwargs={
        "workspace_root": str(tmp_path / "workspace-a"),
        "workspace_volume_name": "workspace-a",
    })
    owner._nexent_sandbox_config = config
    holder = sandbox.SandboxSession() if scope is sandbox.SandboxScope.SESSION else None
    if holder is not None:
        mocker.patch.object(
            pool, "_build_docker_executor", return_value=sandbox._SessionDockerContainerGroup(owner),
        )
    different = replace(config, extra_kwargs={**config.extra_kwargs, field: (
        str(tmp_path / "workspace-b") if field == "workspace_root" else "workspace-b"
    )})
    with pool.acquire_environment(config, LOGGER, session=holder) as valid:
        with pytest.raises(RuntimeError, match="workspace|does not match"), pool.acquire_environment(
            different, LOGGER, session=holder,
        ):
            pass
        assert valid.connection is owner
        owner.cleanup.assert_not_called()


def test_shutdown_reclaims_session_owner_when_kernel_cleanup_cannot_run(docker_owner, mocker):
    pool, original, owner, _build, _kernel = docker_owner
    config = replace(original, scope=sandbox.SandboxScope.SESSION)
    owner._nexent_sandbox_config = config
    group = sandbox._SessionDockerContainerGroup(owner)
    group.acquire()
    kernel = SimpleNamespace(
        _nexent_session_container_group=group, cleanup=Mock(side_effect=group.release),
    )
    mocker.patch.object(pool, "_build_executor", return_value=kernel)
    mocker.patch.object(pool, "_build_docker_executor", return_value=group)
    destroy = mocker.patch.object(pool, "_destroy_executor")

    with pool.acquire_environment(config, LOGGER, session=sandbox.SandboxSession()):
        assert pool.acquire(config, LOGGER, session_container_group=group) is kernel
        pool.shutdown(LOGGER)
    destroy.assert_called_once_with(kernel, LOGGER)
    owner.cleanup.assert_called_once()
    kernel.cleanup()
    owner.cleanup.assert_called_once()


@pytest.mark.parametrize("shutdown", [True, False], ids=["pool-shutdown", "run-cancelled"])
def test_cancel_during_session_kernel_creation_prevents_publication(docker_owner, mocker, shutdown):
    pool, original, owner, _build, _kernel = docker_owner
    config = replace(original, scope=sandbox.SandboxScope.SESSION)
    owner._nexent_sandbox_config = config
    scope = sandbox.RunCancellationScope()
    group = sandbox._SessionDockerContainerGroup(owner)
    kernel = SimpleNamespace(
        _nexent_session_container_group=group, cleanup=Mock(side_effect=group.release),
    )

    def start_kernel(*_args, **_kwargs):
        group.acquire()
        if shutdown:
            pool.shutdown(LOGGER)
        else:
            scope.cancel()
        return kernel

    mocker.patch.object(pool, "_build_docker_executor", return_value=group)
    mocker.patch.object(pool, "_build_executor", side_effect=start_kernel)
    with pool.acquire_environment(config, LOGGER) as lease:
        with pytest.raises(CancelledError):
            pool.acquire(config, LOGGER, session_container_group=group, cancellation_scope=scope)
        assert not pool._executors
        kernel.cleanup.assert_called_once()
        if not shutdown:
            assert lease.connection is owner
            owner.cleanup.assert_not_called()
    owner.cleanup.assert_called_once()


def test_verified_environment_rechecks_mapping_and_journals_kernel(docker_owner, tmp_path, mocker):
    from pathlib import PurePosixPath

    pool, config, owner, _, new_kernel = docker_owner
    mapping = sandbox.SandboxWorkspace(tmp_path, PurePosixPath("/mnt/nexent/workdir/user") / ("a" * 32))
    config.task_state, config.task_verifier, config.docker_references = Mock(), Mock(return_value=mapping), Mock()
    policy = Mock(return_value=mapping)
    mocker.patch.object(sandbox, "_wrap_executor", side_effect=lambda lease, *_: lease)
    kernel = new_kernel.return_value
    kernel.kernel_id = "owned"
    owner.tls_client = Mock()
    owner.tls_client.http.get.side_effect = [
        Mock(status_code=200, json=lambda: {"id": "abandoned"}), Mock(status_code=404),
    ]
    owner.tls_client.http.delete.return_value.status_code = 204
    with pool.acquire_environment(config, LOGGER, check_policy=policy) as lease:
        config.task_state.pin_generation.assert_called_once_with(lease.generation)
        generation, confirm = config.docker_references.reconcile.call_args.args
        assert generation == lease.generation
        assert confirm("kernel", "abandoned")
        owner.tls_client.http.delete.assert_called_once_with("https://fixture/api/kernels/abandoned", timeout=5)
        assert not confirm("exec", "")
        assert pool._acquire_shared_docker_kernel(config, LOGGER, False, environment=lease) is kernel
        config.docker_references.add.assert_called_once_with(generation, "kernel", "owned")
        kernel._confine_task.assert_called_once_with(mapping)
        assert kernel._task_state is config.task_state
        config.task_verifier.return_value = replace(mapping, host_root=tmp_path / "other")
        with pytest.raises(PermissionError, match="Conflicting"):
            kernel._validate_task()
        policy.return_value = None
        with pytest.raises(PermissionError, match="changed"):
            kernel._validate_task()
        config.task_verifier.return_value = None
        with pytest.raises(PermissionError, match="revoked"):
            kernel._validate_task()
    owner.cleanup.assert_not_called()


@pytest.mark.parametrize("interrupted", [False, True])
def test_verified_python_excludes_writers_and_retains_unconfirmed_work(interrupted):
    from nexent.core.agents.sandbox.run_state import SandboxRunState

    kernel = object.__new__(sandbox._JupyterKernelLease)
    state = SandboxRunState(SimpleNamespace(_retain_workspace=False))
    kernel._task_state = state
    kernel._validate_task = Mock()
    kernel._execution_pending = interrupted

    def run(code):
        with pytest.raises(RuntimeError, match="busy"), state.reserve():
            pytest.fail("Another reader entered during execution")
        if interrupted:
            raise ConnectionError("lost")
        return code

    kernel.run_code_raise_errors = run
    if interrupted:
        with pytest.raises(ConnectionError):
            kernel("42")
        assert state.root._retain_workspace
    else:
        assert kernel("42") == "42"
        assert kernel._validate_task.call_count == 2
        assert not state.root._retain_workspace


def test_shared_kubernetes_executor_uses_verified_mount_and_network(tmp_path, mocker):
    from pathlib import PurePosixPath

    owner = sandbox.SandboxOwner("release", "namespace", "runtime", "uid", "10.0.0.1", "epoch")
    profile = sandbox.SystemSandboxProfile("image", "claim", network_disabled=False)
    mapping = sandbox.SandboxWorkspace(tmp_path, PurePosixPath("/mnt/nexent/workdir/user") / ("a" * 32))
    config = sandbox.SandboxConfig(level=sandbox.SandboxLevel.KUBERNETES, scope=sandbox.SandboxScope.SYSTEM,
                                   owner=owner, system_profile=profile, runtime_backend=Mock(), task_state=Mock(),
                                   task_verifier=Mock(return_value=mapping), **profile.policy_defaults())
    connection = config.runtime_backend.ensure_system.return_value
    connection.assert_generation = Mock()
    pool = sandbox.SandboxPoolManager()
    mocker.patch.object(sandbox.SandboxPoolManager, "get_instance", return_value=pool)
    mocker.patch.object(sandbox, "_wrap_executor", side_effect=lambda lease, *_: lease)
    kernel = mocker.patch("nexent.core.agents.sandbox_kubernetes_lease.KubernetesKernelLease").return_value
    assert sandbox.build_python_executor(config, LOGGER) is kernel
    kernel._confine_task.assert_called_once_with(mapping)
    assert kernel._task_network_enabled is True
    assert kernel._task_state is config.task_state
    config.task_state.pin_generation.assert_called_once_with(connection.generation)


def test_missing_verified_workspace_never_publishes_kernel(docker_owner, mocker):
    pool, config, owner, _, new_kernel = docker_owner
    mocker.patch.object(sandbox.SandboxPoolManager, "get_instance", return_value=pool)
    config.task_state, config.task_verifier = Mock(), Mock(return_value=None)
    with pytest.raises(PermissionError, match="verification missing"):
        sandbox.build_python_executor(config, LOGGER)
    with pytest.raises(ValueError, match="verifier"):
        sandbox.build_python_executor(replace(config, scope=sandbox.SandboxScope.SESSION), LOGGER)
    new_kernel.assert_not_called()
    owner.cleanup.assert_not_called()


def test_stop_abandoned_kernel_fails_closed_on_generation_error_and_bad_receipts():
    """Each guard in _stop_abandoned_kernel must reject an unproven stop."""
    lease = sandbox.SandboxEnvironmentLease
    owner = SimpleNamespace(base_url="https://fixture", tls_client=Mock())
    http = owner.tls_client.http
    url = "https://fixture/api/kernels/k1"

    # Generation assertion raises before any HTTP call -> fail closed.
    def boom():
        raise RuntimeError("generation changed")

    assert lease._stop_abandoned_kernel(owner, "k1", boom) is False
    http.get.assert_not_called()

    # GET not 200 -> reject.
    http.get.return_value = Mock(status_code=500)
    assert lease._stop_abandoned_kernel(owner, "k1", lambda: None) is False

    # GET 200 but body id mismatch -> reject.
    http.get.return_value = Mock(status_code=200, json=lambda: {"id": "other"})
    assert lease._stop_abandoned_kernel(owner, "k1", lambda: None) is False

    # DELETE not 204 -> reject.
    http.get.side_effect = [Mock(status_code=200, json=lambda: {"id": "k1"}), Mock(status_code=404)]
    http.delete.return_value = Mock(status_code=500)
    assert lease._stop_abandoned_kernel(owner, "k1", lambda: None) is False

    # DELETE 204 but follow-up GET not 404 -> reject.
    http.get.side_effect = [Mock(status_code=200, json=lambda: {"id": "k1"}), Mock(status_code=200)]
    http.delete.return_value = Mock(status_code=204)
    assert lease._stop_abandoned_kernel(owner, "k1", lambda: None) is False

    # Full proven stop -> accept.
    http.get.side_effect = [Mock(status_code=200, json=lambda: {"id": "k1"}), Mock(status_code=404)]
    http.delete.return_value = Mock(status_code=204)
    assert lease._stop_abandoned_kernel(owner, "k1", lambda: None) is True


def test_confirm_shared_exec_rejects_unproven_or_mismatched_receipts():
    """confirm_shared_exec only accepts a fully matching, exited execution."""
    lease = sandbox.SandboxEnvironmentLease
    api = Mock()
    generation = ("container-1", "2026-01-01T00:00:00Z")

    # Empty identity parts -> reject without inspecting.
    assert lease.confirm_shared_exec(api, ("", "start"), "e1") is False
    assert lease.confirm_shared_exec(api, ("container-1", ""), "e1") is False
    assert lease.confirm_shared_exec(api, generation, "") is False
    api.exec_inspect.assert_not_called()

    def receipt(**overrides):
        state = {"ID": "e1", "ContainerID": "container-1", "Running": False, "ExitCode": 0}
        state.update(overrides)
        return state

    # exec id mismatch.
    api.exec_inspect.return_value = receipt(ID="other")
    assert lease.confirm_shared_exec(api, generation, "e1") is False
    # container mismatch.
    api.exec_inspect.return_value = receipt(ContainerID="other")
    assert lease.confirm_shared_exec(api, generation, "e1") is False
    # still running.
    api.exec_inspect.return_value = receipt(Running=True)
    assert lease.confirm_shared_exec(api, generation, "e1") is False
    # non-int exit code.
    api.exec_inspect.return_value = receipt(ExitCode=None)
    assert lease.confirm_shared_exec(api, generation, "e1") is False
    # out-of-range exit code.
    api.exec_inspect.return_value = receipt(ExitCode=256)
    assert lease.confirm_shared_exec(api, generation, "e1") is False

    # Valid exec receipt but container id mismatch.
    api.exec_inspect.return_value = receipt()
    api.inspect_container.return_value = {"Id": "other", "State": {"Running": True, "StartedAt": "2026-01-01T00:00:00Z"}}
    assert lease.confirm_shared_exec(api, generation, "e1") is False
    # Container not running.
    api.inspect_container.return_value = {"Id": "container-1", "State": {"Running": False, "StartedAt": "2026-01-01T00:00:00Z"}}
    assert lease.confirm_shared_exec(api, generation, "e1") is False
    # Container restarted (StartedAt differs).
    api.inspect_container.return_value = {"Id": "container-1", "State": {"Running": True, "StartedAt": "later"}}
    assert lease.confirm_shared_exec(api, generation, "e1") is False

    # Fully matching receipt -> accept.
    api.inspect_container.return_value = {"Id": "container-1", "State": {"Running": True, "StartedAt": "2026-01-01T00:00:00Z"}}
    assert lease.confirm_shared_exec(api, generation, "e1") is True

    # Inspect raises -> fail closed.
    api.exec_inspect.side_effect = OSError("offline")
    assert lease.confirm_shared_exec(api, generation, "e1") is False


def test_verified_environment_without_gateway_fails_closed(docker_owner, mocker):
    """A verified environment whose connection lost its gateway must not fall back."""
    pool, config, owner, _, new_kernel = docker_owner
    environment = SimpleNamespace(connection=SimpleNamespace(base_url=None, container=None))
    with pytest.raises(SandboxBackendUnavailableError, match="Missing Docker Gateway"):
        pool._acquire_shared_docker_kernel(config, LOGGER, False, environment=environment)
    new_kernel.assert_not_called()
    owner.cleanup.assert_not_called()


def test_verified_environment_kernel_failure_never_migrates(docker_owner, mocker):
    """A kernel handshake failure on an authorized workspace re-raises without rebuild."""
    pool, config, owner, _, new_kernel = docker_owner
    discard = mocker.patch.object(pool, "_discard_docker_owner")
    get_owner = mocker.patch.object(pool, "_get_or_create_shared_docker_owner")
    new_kernel.side_effect = OSError("kernel handshake failed")
    environment = SimpleNamespace(connection=owner)
    with pytest.raises(OSError, match="kernel handshake failed"):
        pool._acquire_shared_docker_kernel(config, LOGGER, False, environment=environment)
    discard.assert_not_called()
    get_owner.assert_not_called()
    owner.cleanup.assert_not_called()


def test_cancelled_kernel_lease_keeps_shared_owner(docker_owner, mocker):
    """Run cancellation during kernel creation re-raises without discarding the owner."""
    pool, config, owner, _, new_kernel = docker_owner
    discard = mocker.patch.object(pool, "_discard_docker_owner")
    new_kernel.side_effect = CancelledError("run cancelled")
    with pytest.raises(CancelledError):
        pool._acquire_shared_docker_kernel(config, LOGGER, False)
    discard.assert_not_called()
    owner.cleanup.assert_not_called()


def test_stopped_owner_is_rebuilt_once_then_fails(docker_owner, mocker):
    """A dead owner is discarded and rebuilt once; a second failure surfaces."""
    pool, config, owner, _, new_kernel = docker_owner
    mocker.patch.object(pool, "_is_alive", return_value=False)
    discard = mocker.patch.object(pool, "_discard_docker_owner")
    get_owner = mocker.patch.object(pool, "_get_or_create_shared_docker_owner", return_value=owner)
    with pytest.raises(RuntimeError, match="after rebuilding the shared sandbox"):
        pool._acquire_shared_docker_kernel(config, LOGGER, False)
    assert get_owner.call_count == 2
    assert discard.call_count == 2
    new_kernel.assert_not_called()


@pytest.mark.parametrize("denied", [False, True])
def test_verified_session_confines_kernel_before_use(docker_owner, mocker, tmp_path, denied):
    from pathlib import PurePosixPath

    pool, original, owner, start, _ = docker_owner
    mapping = sandbox.SandboxWorkspace(tmp_path, PurePosixPath("/mnt/nexent/workdir/user/run"))
    verify = Mock(return_value=mapping)
    config = replace(original, scope=sandbox.SandboxScope.SESSION, task_state=Mock(), task_verifier=verify)
    owner._nexent_sandbox_config = config
    holder = sandbox.SandboxSession()
    group = sandbox._SessionDockerContainerGroup(owner)
    kernel = SimpleNamespace(
        _nexent_session_container_group=group, cleanup=Mock(side_effect=group.release),
        _confine_task=Mock(side_effect=PermissionError("guard rejected") if denied else None),
    )

    def start_kernel(*args, **kwargs):
        group.acquire()
        return kernel

    start.side_effect = start_kernel
    mocker.patch.object(pool, "_build_docker_executor", return_value=group)
    mocker.patch.object(sandbox.SandboxPoolManager, "get_instance", return_value=pool)
    with pool.acquire_environment(config, LOGGER, session=holder):
        if denied:
            with pytest.raises(PermissionError, match="guard rejected"):
                sandbox.build_python_executor(config, LOGGER, session=holder)
        else:
            assert sandbox.build_python_executor(config, LOGGER, session=holder) is kernel
            assert kernel._task_state is config.task_state
            verify.side_effect = PermissionError("grant revoked")
            with pytest.raises(PermissionError, match="grant revoked"):
                kernel._validate_task()
            sandbox.release_python_executor(kernel, LOGGER)
        kernel._confine_task.assert_called_once_with(mapping)
        kernel.cleanup.assert_called_once()
        owner.cleanup.assert_not_called()
    owner.cleanup.assert_called_once()
