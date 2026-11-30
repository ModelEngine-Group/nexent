# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Render Docker Compose log rotation policies without a daemon."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

import pytest

from shared.asset_registry import AssetDependencyError
from shared.case_evidence import write_case_evidence
from shared.config import repo_root


CASE_ID = "DEPLOY-COLLECTOR-LOGGING-D5-001"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D5"), pytest.mark.deploy]
ROTATION_POLICY = {"driver": "json-file", "options": {"max-size": "10m", "max-file": "3"}}
PROVIDER_SERVICES = {
    "otlp": set(),
    "phoenix": {"nexent-phoenix"},
    "langfuse": {
        "nexent-langfuse-worker", "nexent-langfuse-web", "nexent-langfuse-clickhouse",
        "nexent-langfuse-minio", "nexent-langfuse-redis", "nexent-langfuse-postgres",
    },
    "langsmith": set(),
}


def render_logging(directory, compose_filename, profiles, **compose_environment):
    docker = shutil.which("docker")
    if not docker:
        raise AssetDependencyError("deployment", "docker", CASE_ID, detail="Docker Compose v2 is required")

    deploy = repo_root() / "deploy"
    compose_dir = directory / "deploy/docker/compose"
    compose_dir.mkdir(parents=True)
    compose_file = compose_dir / compose_filename
    shutil.copyfile(deploy / "docker/compose" / compose_filename, compose_file)
    shutil.copyfile(deploy / "docker/compose/docker-compose-ops.yml", compose_dir / "docker-compose-ops.yml")
    env_dir = directory / "deploy/env"
    env_dir.mkdir()
    for filename in (".env", "monitoring.env"):
        (env_dir / filename).touch()

    command = [
        docker, "compose",
        "--env-file", str(deploy / "env/image-source.general.env"),
        "--env-file", str(deploy / "env/.env.example"),
        "--env-file", str(deploy / "env/monitoring.env.example"),
    ]
    for profile in profiles:
        command.extend(["--profile", profile])
    command.extend(["-f", str(compose_file), "config", "--format", "json"])
    result = subprocess.run(
        command,
        env={
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(directory),
            "DOCKER_CONFIG": os.environ.get("DOCKER_CONFIG", str(Path.home() / ".docker")),
            "DOCKER_HOST": f"unix://{directory / 'unused.sock'}",
            "APP_VERSION": "0.0.0",
            "ROOT_DIR": str(directory / "data"),
            "JWT_SECRET": "compose-log-rotation-test-only",
            "NEXENT_POSTGRES_PASSWORD": "compose-log-rotation-test-only",
            **compose_environment,
        },
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stderr
    return {
        service.get("container_name", name): service.get("logging")
        for name, service in json.loads(result.stdout)["services"].items()
    }


@pytest.mark.parametrize("provider", PROVIDER_SERVICES)
def test_monitoring_log_rotation_for_provider(tmp_path, provider):
    profiles = [provider] if PROVIDER_SERVICES[provider] else []
    suffix = "" if provider == "otlp" else f"-{provider}"
    with TemporaryDirectory(dir=tmp_path) as temp_dir:
        directory = Path(temp_dir)
        logging = render_logging(
            directory, "docker-compose-monitoring.yml", profiles,
            MONITORING_PROVIDER=provider,
            OTEL_COLLECTOR_CONFIG_FILE=f"../assets/monitoring/otel-collector{suffix}-config.yml",
        )

    assert not directory.exists()
    assert logging == dict.fromkeys(PROVIDER_SERVICES[provider] | {"nexent-otel-collector"}, ROTATION_POLICY)
    write_case_evidence(f"monitoring-log-rotation-{provider}", {
        "provider": provider, "logging": logging, "cleanup_verified": True,
    })


@pytest.mark.parametrize("compose_filename", ["docker-compose.yml", "docker-compose.prod.yml"])
def test_main_stack_log_rotation(tmp_path, compose_filename):
    with TemporaryDirectory(dir=tmp_path) as temp_dir:
        directory = Path(temp_dir)
        logging = render_logging(directory, compose_filename, ("terminal", "https"))

    assert not directory.exists()
    assert {"nexent-redis", "nexent-nginx", "nexent-openssh-server"} <= logging.keys()
    assert logging["nexent-redis"] == ROTATION_POLICY
    for name, policy in logging.items():
        assert policy is not None, name
        assert policy["driver"] == "json-file", name
        assert policy["options"]["max-file"] == "3", name
        assert policy["options"]["max-size"] in {"10m", "100m"}, name
    evidence_name = compose_filename.removesuffix(".yml").replace(".", "-")
    write_case_evidence(f"main-stack-log-rotation-{evidence_name}", {
        "compose": compose_filename, "logging": logging, "cleanup_verified": True,
    })
