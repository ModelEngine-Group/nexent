# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Isolated Docker owners and observations for lazy sandbox acceptance."""

import logging
import os
from uuid import uuid4

import docker
import pytest
from nexent.core.agents.sandbox import execution as sandbox

LOGGER = logging.getLogger(__name__)


@pytest.fixture
def docker_sandbox(monkeypatch):
    client = docker.from_env(timeout=30)
    prefix = "nexent-sbl-" + uuid4().hex[:12]
    image = os.environ.get("NEXENT_SANDBOX_LEASE_TEST_IMAGE", "nexent/nexent-sandbox:v2.9.1")
    pool = sandbox.SandboxPoolManager()

    def containers():
        return [item for item in client.containers.list(all=True, filters={"name": prefix + "-"})
                if item.name.startswith(prefix + "-")]

    try:
        assert client.info()["OSType"] == "linux"
        client.images.get(image)
        monkeypatch.setattr(docker, "from_env", lambda: client)
        monkeypatch.setattr(sandbox.SandboxPoolManager, "get_instance", lambda: pool)
        monkeypatch.setattr(sandbox, "SANDBOX_CONTAINER_NAME", prefix + "-system")
        monkeypatch.setattr(sandbox, "SANDBOX_SESSION_CONTAINER_PREFIX", prefix + "-session")
        monkeypatch.setattr(sandbox, "_is_containerized_runtime", lambda: False)
        yield client, pool, image, containers
    finally:
        try:
            pool.shutdown(LOGGER)
            remaining = containers()
            for container in remaining:
                container.remove(force=True)
            assert not remaining, "Fixture-owned containers remain after SDK cleanup"
        finally:
            client.close()


def live_kernels(connection):
    response = connection.tls_client.http.get(connection.base_url + "/api/kernels", timeout=5)
    response.raise_for_status()
    return {kernel["id"] for kernel in response.json()}
