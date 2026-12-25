# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Single-node Elasticsearch used exclusively by the step-index integration Case."""

import subprocess
import time
from uuid import uuid4

import pytest
from elasticsearch import Elasticsearch

from shared.ops_monitoring_runtime import (
    DEFAULT_ELASTICSEARCH_IMAGE,
    ES_READY_TIMEOUT_SECONDS,
)


def _docker(*args):
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout.strip()


@pytest.fixture(scope="module")
def isolated_step_es():
    owner = uuid4().hex
    label = f"nexent.test.trajectory-index={owner}"

    def owned():
        return _docker("ps", "-aq", "--no-trunc", "--filter", "label=" + label).splitlines()

    try:
        container = _docker(
            "run",
            "-d",
            "--label",
            label,
            "--name",
            f"nexent-step-es-{owner}",
            "-p",
            "127.0.0.1::9200",
            "-e",
            "discovery.type=single-node",
            "-e",
            "xpack.security.enabled=false",
            "-e",
            "xpack.security.http.ssl.enabled=false",
            "-e",
            "xpack.security.transport.ssl.enabled=false",
            "-e",
            "ES_JAVA_OPTS=-Xms512m -Xmx512m",
            DEFAULT_ELASTICSEARCH_IMAGE,
        )
        assert owned() == [container]
        address = _docker("port", container, "9200/tcp")
        host, port = address.rsplit(":", 1)
        assert host == "127.0.0.1" and port.isdecimal()
        endpoint = f"http://{host}:{port}"
        deadline = time.monotonic() + ES_READY_TIMEOUT_SECONDS
        with Elasticsearch(endpoint, request_timeout=3, max_retries=0) as probe:
            while not probe.ping():
                if time.monotonic() >= deadline:
                    pytest.fail("Private Elasticsearch node did not start")
                time.sleep(1)
            health = probe.options(request_timeout=25).cluster.health(wait_for_status="yellow", timeout="20s")
            assert not health["timed_out"] and health["number_of_nodes"] == 1
        yield endpoint
    finally:
        # The label also identifies a container created just before a startup timeout.
        for container_id in owned():
            _docker("rm", "-f", "-v", container_id)
        assert not owned()
