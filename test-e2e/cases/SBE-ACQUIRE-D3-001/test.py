# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Prove physical Docker environment and kernel lifetimes through the SDK."""

import logging
import os
from concurrent.futures import CancelledError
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
    return [container for container in client.containers.list(all=True)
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
