# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Prove physical Docker environment and kernel lifetimes through the SDK."""

import logging
import os
from concurrent.futures import CancelledError, ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from time import monotonic, sleep
from uuid import uuid4

import docker
import pytest
from nexent.core.agents.sandbox import execution as sandbox

LOGGER = logging.getLogger(__name__)
pytestmark = [pytest.mark.case_id("SBE-ACQUIRE-D3-001"), pytest.mark.stage("D3")]


@pytest.fixture
def owned_pool(monkeypatch):
    image = os.environ.get("NEXENT_SANDBOX_LEASE_TEST_IMAGE", "nexent/nexent-sandbox:v2.9.1")
    client = docker.from_env(timeout=30)
    prefix = "nexent-sbe-" + uuid4().hex[:12]
    pool = sandbox.SandboxPoolManager()
    try:
        if client.info()["OSType"] != "linux":
            pytest.skip("This case requires a Linux Docker fixture")
        try:
            client.images.get(image)
        except docker.errors.ImageNotFound:
            pytest.skip("The configured local Nexent sandbox fixture image is unavailable")

        monkeypatch.setattr(docker, "from_env", lambda: client)
        monkeypatch.setattr(sandbox.SandboxPoolManager, "get_instance", lambda: pool)
        monkeypatch.setattr(sandbox, "SANDBOX_CONTAINER_NAME", prefix + "-system")
        monkeypatch.setattr(sandbox, "SANDBOX_SESSION_CONTAINER_PREFIX", prefix + "-session")
        # Use the test runner's local published control port and avoid shared network changes.
        monkeypatch.setattr(sandbox, "_is_containerized_runtime", lambda: False)
        yield pool, client, image, prefix
    finally:
        try:
            pool.shutdown(LOGGER)
            leftovers = owned_containers(client, prefix)
            for container in leftovers:
                container.remove(force=True)
            assert not leftovers, "The SDK left an owned fixture container after releasing its resources"
        finally:
            client.close()


def owned_containers(client, prefix):
    return [container for container in client.containers.list(all=True, filters={"name": prefix})
            if container.name.startswith(prefix + "-")]


def kernel_ids(owner):
    response = owner.tls_client.http.get(owner.base_url + "/api/kernels", timeout=5)
    response.raise_for_status()
    return {kernel["id"] for kernel in response.json()}


@pytest.mark.parametrize("scope", [sandbox.SandboxScope.SYSTEM, sandbox.SandboxScope.SESSION])
def test_docker_environment_lease_lifecycle(owned_pool, scope):
    pool, client, image, prefix = owned_pool
    config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, scope=scope, docker_image=image,
        failure_policy="error", network_disabled=False, timeout_seconds=30,
    )
    session = sandbox.SandboxSession() if scope is sandbox.SandboxScope.SESSION else None
    with pool.acquire_environment(config, LOGGER, session=session) as first:
        owner = first.connection
        assert first.generation == (owner.container.id, owner.container.attrs["State"]["StartedAt"])
        assert kernel_ids(owner) == set()
        with pool.acquire_environment(config, LOGGER, session=session) as second:
            assert second.connection.container.id == owner.container.id
            assert kernel_ids(owner) == set()
            kernel = pool.acquire(config, LOGGER, session_container_group=first.session_container_group)
            try:
                assert kernel._nexent_backend == "docker"
                assert kernel.container.id == owner.container.id
                assert kernel_ids(owner) == {kernel.kernel_id}
            finally:
                pool.release(kernel, LOGGER)
            assert kernel_ids(owner) == set()
        assert [container.id for container in owned_containers(client, prefix)] == [owner.container.id]
        assert first.connection is owner
    remaining_ids = [container.id for container in owned_containers(client, prefix)]
    assert remaining_ids == ([owner.container.id] if scope is sandbox.SandboxScope.SYSTEM else [])


def test_cancelled_or_denied_docker_borrow_preserves_existing_owner(owned_pool):
    pool, client, image, prefix = owned_pool
    config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, scope=sandbox.SandboxScope.SYSTEM,
        docker_image=image, failure_policy="local", network_disabled=False, timeout_seconds=30,
    )
    cancelled = sandbox.RunCancellationScope()
    cancelled.cancel()
    with pytest.raises(CancelledError):
        pool.acquire_environment(config, LOGGER, cancellation_scope=cancelled)
    assert owned_containers(client, prefix) == []

    with pool.acquire_environment(config, LOGGER) as first:
        owner = first.connection

        def deny(connection):
            assert connection.container.id == owner.container.id
            raise PermissionError("test policy rejected a live environment")

        with pytest.raises(PermissionError, match="test policy"):
            pool.acquire_environment(config, LOGGER, check_policy=deny)
        with pool.acquire_environment(config, LOGGER) as allowed:
            assert allowed.connection.container.id == owner.container.id
            assert kernel_ids(owner) == set()

    assert [container.id for container in owned_containers(client, prefix)] == [owner.container.id]


@pytest.mark.parametrize("order", ["python-first", "environment-first", "concurrent"])
def test_python_and_direct_execution_share_the_session(owned_pool, order):
    pool, client, image, prefix = owned_pool
    config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, scope=sandbox.SandboxScope.SESSION, docker_image=image,
        failure_policy="error", network_disabled=False, timeout_seconds=30,
    )
    session = sandbox.SandboxSession()
    leases = []
    kernels = []

    def borrow():
        lease = pool.acquire_environment(config, LOGGER, session=session)
        leases.append(lease)
        return lease

    def start_kernel():
        kernel = sandbox.build_python_executor(config, LOGGER, session=session)
        kernels.append(kernel)
        return kernel

    gate = Barrier(2)

    def start_together(action):
        gate.wait(timeout=5)
        return action()

    try:
        if order == "python-first":
            kernel, lease = start_kernel(), borrow()
        elif order == "environment-first":
            lease = borrow()
            assert kernel_ids(lease.connection) == set()
            kernel = start_kernel()
        else:
            with ThreadPoolExecutor(max_workers=2) as threads:
                direct = threads.submit(start_together, borrow)
                python = threads.submit(start_together, start_kernel)
                lease, kernel = direct.result(timeout=45), python.result(timeout=45)
        owner = lease.connection
        assert owner.container.id == kernel.container.id
        assert [container.id for container in owned_containers(client, prefix)] == [kernel.container.id]
        assert kernel_ids(owner) == {kernel.kernel_id}
        lease.close()
        assert client.containers.get(kernel.container.id).status == "running"
    finally:
        for lease in leases:
            lease.close()
        for kernel in kernels:
            pool.release(kernel, LOGGER)
    assert owned_containers(client, prefix) == []


@pytest.mark.parametrize("mismatch", ["declared-mode", "live-network"])
def test_offline_policy_cannot_reuse_an_online_or_legacy_bridge_owner(owned_pool, mismatch):
    pool, client, image, prefix = owned_pool
    config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, scope=sandbox.SandboxScope.SYSTEM, docker_image=image,
        failure_policy="error", network_disabled=mismatch == "live-network", timeout_seconds=30,
    )

    def require_isolated_network(connection):
        attached = connection.container.attrs["NetworkSettings"]["Networks"]
        assert attached
        if any(not client.networks.get(name).attrs["Internal"] for name in attached):
            raise PermissionError("Sandbox has a non-isolated network attachment")

    with pool.acquire_environment(config, LOGGER) as initial:
        owner = initial.connection
        if mismatch == "declared-mode":
            with pytest.raises(sandbox.SandboxBackendUnavailableError, match="does not match"):
                pool.acquire_environment(replace(config, network_disabled=True), LOGGER)
        else:
            with pytest.raises(PermissionError, match="non-isolated network"):
                pool.acquire_environment(config, LOGGER, check_policy=require_isolated_network)
        assert [container.id for container in owned_containers(client, prefix)] == [owner.container.id]
        assert initial.connection is owner
        assert kernel_ids(owner) == set()


@pytest.mark.parametrize("interruption", ["cancel", "disconnect"])
def test_running_exec_keeps_its_session_until_exit_is_confirmed(owned_pool, interruption):
    pool, client, image, _prefix = owned_pool
    config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, scope=sandbox.SandboxScope.SESSION, docker_image=image,
        failure_policy="error", network_disabled=False, timeout_seconds=30,
    )
    cancellation = sandbox.RunCancellationScope()
    with pool.acquire_environment(config, LOGGER, cancellation_scope=cancellation) as lease:
        owner = lease.connection
        container_id = owner.container.id
        assert kernel_ids(owner) == set()
        finish = lease.retain_execution()
        try:
            execution_id = client.api.exec_create(
                container_id, ["python", "-u", "-c", "import time; print('started'); time.sleep(4)"],
                user="sandbox",
            )["Id"]
            stream = client.api.exec_start(execution_id, stream=True)
            try:
                assert b"started" in next(stream)
                assert client.api.exec_inspect(execution_id)["Running"]
                if interruption == "cancel":
                    cancellation.cancel()
                    with pytest.raises(CancelledError):
                        _ = lease.connection
            finally:
                stream.close()
            lease.close()
            assert client.containers.get(container_id).status == "running"
            assert client.api.exec_inspect(execution_id)["Running"]
            deadline = monotonic() + 10
            while (state := client.api.exec_inspect(execution_id))["Running"]:
                assert monotonic() < deadline, "The bounded test process did not exit"
                sleep(0.05)
            assert state["ExitCode"] == 0
        finally:
            finish()
            finish()
        with pytest.raises(docker.errors.NotFound):
            client.containers.get(container_id)


@pytest.mark.parametrize("keep_environment", [True, False], ids=["mixed", "kernel-only"])
def test_shutdown_reclaims_outstanding_session_kernel(owned_pool, keep_environment):
    pool, client, image, prefix = owned_pool
    config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, scope=sandbox.SandboxScope.SESSION, docker_image=image,
        failure_policy="error", network_disabled=False, timeout_seconds=30,
    )
    session = sandbox.SandboxSession()
    with pool.acquire_environment(config, LOGGER, session=session) as lease:
        owner = lease.connection
        kernel = sandbox.build_python_executor(config, LOGGER, session=session)
        try:
            assert kernel_ids(owner) == {kernel.kernel_id}
            if not keep_environment:
                lease.close()
            pool.shutdown(LOGGER)
            assert owned_containers(client, prefix) == []
        finally:
            pool.release(kernel, LOGGER)


def test_legacy_workspace_requirement_rejects_unmounted_system_owner(owned_pool, tmp_path):
    pool, client, image, prefix = owned_pool
    config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, scope=sandbox.SandboxScope.SYSTEM, docker_image=image,
        failure_policy="error", network_disabled=False, timeout_seconds=30,
    )
    with pool.acquire_environment(config, LOGGER) as lease:
        owner = lease.connection
        config.extra_kwargs["workspace_root"] = str(tmp_path / "workspace")
        with pytest.raises(RuntimeError, match="workspace|does not match"), pool.acquire_environment(config, LOGGER):
            pass
        assert [container.id for container in owned_containers(client, prefix)] == [owner.container.id]
        assert kernel_ids(owner) == set()


@pytest.fixture
def recovery_config(owned_pool, tmp_path):
    return sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, scope=sandbox.SandboxScope.SYSTEM, docker_image=owned_pool[2],
        failure_policy="error", network_disabled=False, timeout_seconds=30, workspace_mode="bind",
        container_workspace_root="/mnt/nexent/workdir", extra_kwargs={"workspace_root": str(tmp_path)},
    )


def test_new_pool_preserves_system_kernel(owned_pool, recovery_config, tmp_path, monkeypatch):
    pool, client, image, prefix = owned_pool
    with pool.acquire_environment(recovery_config, LOGGER) as lease:
        owner = lease.connection
        kernel = pool.acquire(recovery_config, LOGGER)
        try:
            kernel.run_code_raise_errors("recovery_marker = 4605")
            original = {kernel.kernel_id}
            assert kernel_ids(owner) == original
            for changes in (
                {"extra_kwargs": {"workspace_root": str(tmp_path / "other")}},
                {"memory_limit_mb": 4096}, {"cpu_quota": 0.5}, {"docker_image": image + "-other"},
            ):
                fresh = sandbox.SandboxPoolManager()
                try:
                    for acquire in (fresh.acquire_environment, fresh.acquire):
                        with pytest.raises(sandbox.SandboxBackendUnavailableError):
                            acquire(replace(recovery_config, **changes), LOGGER)
                        assert not fresh._system_containers
                        assert not fresh._environment_leases and not fresh._executors
                finally:
                    fresh.shutdown(LOGGER)
                assert [item.id for item in owned_containers(client, prefix)] == [owner.container.id]
                assert lease.connection is owner
                assert kernel_ids(owner) == original
                assert kernel.run_code_raise_errors("print(recovery_marker)").logs.strip() == "4605"

            # A native bridge is not a valid offline or restricted control network.
            with monkeypatch.context() as patch:
                patch.setattr(sandbox, "_is_containerized_runtime", lambda: True)
                for proxy in (None, RejectUnexpectedProxy()):
                    protected = replace(recovery_config, network_disabled=True,
                                        require_internal_docker_network=True, network_proxy=proxy)
                    fresh = sandbox.SandboxPoolManager()
                    try:
                        with pytest.raises(sandbox.SandboxBackendUnavailableError, match="network mode differs; container preserved"):
                            fresh.acquire_environment(protected, LOGGER)
                        assert not fresh._system_containers
                    finally:
                        fresh.shutdown(LOGGER)
                    assert lease.connection is owner
                    assert kernel_ids(owner) == original
                    assert kernel.run_code_raise_errors("print(recovery_marker)").logs.strip() == "4605"
        finally:
            pool.release(kernel, LOGGER)


class RejectUnexpectedProxy:
    def attach(self, *args, **kwargs):
        pytest.fail("Network rejection must precede proxy attachment")


def test_new_pool_preserves_kernel_free_exec(owned_pool, recovery_config):
    pool, client, _, _ = owned_pool
    with pool.acquire_environment(recovery_config, LOGGER) as lease:
        owner = lease.connection
        assert kernel_ids(owner) == set()
        exec_id = client.api.exec_create(
            owner.container.id, ["python", "-u", "-c", "import time; print('ready'); time.sleep(4); print('done')"],
        )["Id"]
        stream = client.api.exec_start(exec_id, stream=True)
        fresh = sandbox.SandboxPoolManager()
        try:
            assert b"ready" in next(stream)
            assert client.api.exec_inspect(exec_id)["Running"]
            with pytest.raises(sandbox.SandboxBackendUnavailableError, match="workspace"):
                fresh.acquire_environment(replace(recovery_config, container_workspace_root="/mnt/other"), LOGGER)
            assert not fresh._system_containers
            assert lease.connection is owner
            assert b"done" in b"".join(stream)
            assert client.api.exec_inspect(exec_id)["ExitCode"] == 0
            assert kernel_ids(owner) == set()
        finally:
            stream.close()
            fresh.shutdown(LOGGER)


def test_new_pool_recovers_matching_system(owned_pool, recovery_config):
    pool, _, _, _ = owned_pool
    with pool.acquire_environment(recovery_config, LOGGER) as first:
        generation = first.generation
    # Simulate a departed Runtime without invoking its destructive pool shutdown.
    pool._system_containers.pop(recovery_config.docker_image).tls_client.close()
    fresh = sandbox.SandboxPoolManager()
    try:
        with fresh.acquire_environment(recovery_config, LOGGER) as recovered:
            assert recovered.generation == generation
            assert kernel_ids(recovered.connection) == set()
    finally:
        fresh.shutdown(LOGGER)
