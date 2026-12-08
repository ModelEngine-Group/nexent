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


def test_shutdown_during_session_kernel_creation_prevents_publication(docker_owner, mocker):
    pool, original, owner, _build, _kernel = docker_owner
    config = replace(original, scope=sandbox.SandboxScope.SESSION)
    group = sandbox._SessionDockerContainerGroup(owner)
    group.acquire()
    kernel = SimpleNamespace(
        _nexent_session_container_group=group, cleanup=Mock(side_effect=group.release),
    )

    def start_kernel(*_args, **_kwargs):
        pool.shutdown(LOGGER)
        return kernel

    mocker.patch.object(pool, "_build_executor", side_effect=start_kernel)
    with pytest.raises(CancelledError):
        pool.acquire(config, LOGGER)
    assert not pool._executors
    kernel.cleanup.assert_called_once()
    owner.cleanup.assert_called_once()
