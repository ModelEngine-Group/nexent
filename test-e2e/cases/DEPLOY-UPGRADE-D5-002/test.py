# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise the Docker upgrade probe against a private PostgreSQL server."""

import os
import re
import subprocess
import time
from uuid import uuid4

import pytest

from shared.asset_registry import AssetDependencyError
from shared.case_evidence import write_case_evidence
from shared.config import repo_root


CASE_ID = "DEPLOY-UPGRADE-D5-002"
IMAGE = "postgres:15-alpine"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D5"), pytest.mark.deploy]

# Route only the upgrade function's PostgreSQL operations to the owned container.
ROUTE = r"""
docker() {
  case "$1" in
    inspect) [[ $# == 4 && $2 == --format && $4 == nexent-postgresql ]] || return 1
             command docker inspect --format "$3" "$TEST_CONTAINER" ;;
    exec)    [[ $2 == nexent-postgresql ]] || return 1
             shift 2
             command docker exec "$TEST_CONTAINER" "$@" ;;
    *)       return 1 ;;
  esac
}
docker_upgrade_ready nexent-postgresql
"""


def docker(*args, env=None):
    result = subprocess.run(["docker", *args], env=env, capture_output=True, check=True, text=True, timeout=20)
    return (result.stdout + result.stderr if args[0] == "logs" else result.stdout).strip()


@pytest.mark.parametrize("role,database", [("root", "nexent"), ("custom_app", "Custom DB")])
def test_upgrade_postgres_probe(role, database):
    deploy = (repo_root() / "deploy/docker/deploy.sh").read_text(encoding="utf-8")
    probe = re.search(r"^docker_upgrade_ready\(\) \{\n.*?^\}", deploy, re.MULTILINE | re.DOTALL)
    assert probe, "Missing docker_upgrade_ready in Docker deployment script"
    try:
        image = docker("image", "inspect", "--format", "{{.Id}}", IMAGE)
    except (OSError, subprocess.SubprocessError) as exc:
        raise AssetDependencyError("images", IMAGE, CASE_ID, detail="Local PostgreSQL image required") from exc

    evidence = {"role": role, "database": database}
    container = docker(
        "create", "--name", f"nexent-upgrade-probe-{uuid4().hex}", "--network", "none",
        "--tmpfs", "/var/lib/postgresql/data:rw,size=160m", "-e", "POSTGRES_PASSWORD",
        "-e", f"POSTGRES_USER={role}", "-e", f"POSTGRES_DB={database}",
        image, "postgres", "-c", "log_connections=on", env={**os.environ, "POSTGRES_PASSWORD": uuid4().hex},
    )
    try:
        docker("start", container)
        sql = ("exec", container, "psql", "-XqAt", "-U", role, "-d", database, "-c")
        # The entrypoint's temporary init server never listens on TCP.
        deadline = time.monotonic() + 45
        while True:
            try:
                docker("exec", container, "pg_isready", "-q", "-h", "127.0.0.1", "-U", role, "-d", database)
                break
            except subprocess.CalledProcessError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.25)
        assert docker(*sql, "SELECT current_user, current_database()") == f"{role}|{database}"
        before = docker("logs", container)
        env = {**os.environ, "TEST_CONTAINER": container, "POSTGRES_USER": "host_user", "POSTGRES_DB": "host_db"}
        evidence["exit_codes"] = [
            subprocess.run(["bash", "-c", probe.group() + ROUTE], env=env, timeout=15).returncode
            for _ in range(3)
        ]
        evidence["query_result"] = docker(*sql, "SELECT 1")
        # Drain both log streams before counting the probe connections.
        docker("stop", "-t", "5", container)
        after = docker("logs", container)
        evidence["new_fatal"] = after.count("FATAL:") - before.count("FATAL:")
        marker = "application_name=pg_isready"
        evidence["connections"] = after.count(marker) - before.count(marker)
        assert evidence["exit_codes"] == [0, 0, 0]
        assert evidence["new_fatal"] == 0
        assert evidence["connections"] == 3
        assert evidence["query_result"] == "1"
    finally:
        docker("rm", "-fv", container)
        evidence["removed"] = not docker("ps", "-aq", "--filter", f"id={container}")
        write_case_evidence(f"upgrade-probe-{role}", evidence)
        assert evidence["removed"]
