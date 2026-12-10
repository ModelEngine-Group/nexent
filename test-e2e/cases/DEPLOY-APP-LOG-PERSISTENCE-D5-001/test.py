# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Check persistent log mounts and rotation settings in both Compose deployments."""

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


CASE_ID = "DEPLOY-APP-LOG-PERSISTENCE-D5-001"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D5"), pytest.mark.deploy]
LOG_ROOT = "/mnt/nexent-data/logs"
CONSOLE_POLICY = {"driver": "json-file", "options": {"max-size": "10m", "max-file": "3"}}
FILE_ROTATION_DEFAULTS = {
    "LOG_ROTATION_INTERVAL": "1",
    "LOG_MAX_BYTES": "52428800",
    "LOG_BACKUP_COUNT": "30",
}
FILE_ROTATION_OVERRIDES = {
    "LOG_ROTATION_INTERVAL": "3",
    "LOG_MAX_BYTES": "2097152",
    "LOG_BACKUP_COUNT": "7",
}


@pytest.mark.parametrize("compose_filename", ["docker-compose.yml", "docker-compose.prod.yml"])
@pytest.mark.parametrize("component", ["gateway", "web"])
@pytest.mark.parametrize(
    "rotation_overrides",
    [pytest.param({}, id="defaults"), pytest.param(FILE_ROTATION_OVERRIDES, id="overrides")],
)
def test_rendered_application_log_configuration(tmp_path, compose_filename, component, rotation_overrides):
    docker = shutil.which("docker")
    if not docker:
        raise AssetDependencyError("deployment", "docker", CASE_ID, detail="Docker Compose v2 is required")

    deploy = repo_root() / "deploy"
    with TemporaryDirectory(dir=tmp_path) as temp_dir:
        directory = Path(temp_dir)
        root_dir = directory / "data"
        compose_dir = directory / "deploy/docker/compose"
        compose_dir.mkdir(parents=True)
        for filename in (compose_filename, "docker-compose-ops.yml"):
            shutil.copyfile(deploy / "docker/compose" / filename, compose_dir / filename)
        env_dir = directory / "deploy/env"
        env_dir.mkdir()
        env_file = env_dir / ".env"
        env_lines = (deploy / "env/.env.example").read_text(encoding="utf-8").splitlines()
        env_lines = [line for line in env_lines if line.partition("=")[0] not in FILE_ROTATION_DEFAULTS]
        env_lines.extend(f"{name}={value}" for name, value in rotation_overrides.items())
        env_file.write_text("\n".join(env_lines) + "\n", encoding="utf-8")
        (env_dir / "monitoring.env").touch()
        result = subprocess.run(
            [
                docker, "compose",
                "--env-file", str(deploy / "env/image-source.general.env"),
                "--env-file", str(env_file),
                "-f", str(compose_dir / compose_filename), "config", "--format", "json",
            ],
            env={
                "PATH": os.environ.get("PATH", os.defpath),
                "HOME": temp_dir,
                "DOCKER_CONFIG": os.environ.get("DOCKER_CONFIG", str(Path.home() / ".docker")),
                "DOCKER_HOST": f"unix://{directory / 'unused.sock'}",
                "APP_VERSION": "0.0.0",
                "ROOT_DIR": str(root_dir),
                "JWT_SECRET": "compose-log-persistence-test-only",
                "NEXENT_POSTGRES_PASSWORD": "compose-log-persistence-test-only",
            },
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, check=False,
        )
    assert not directory.exists()
    assert result.returncode == 0, result.stderr
    service = json.loads(result.stdout)["services"][f"nexent-{component}"]
    mounts = [mount for mount in service.get("volumes", []) if mount["target"] == LOG_ROOT]
    assert len(mounts) == 1, f"missing or ambiguous {component} bind for {LOG_ROOT}"
    mount, = mounts
    assert mount["type"] == "bind"
    assert mount["source"] == str(root_dir / "logs")
    assert not mount.get("read_only", False)
    log_dir = f"{LOG_ROOT}/{component}"
    if component == "gateway":
        assert service["environment"].get("GATEWAY_LOG_DIR") == log_dir
    else:
        assert "WEB_LOG_DIR" not in service["environment"]
    assert service["logging"] == CONSOLE_POLICY
    expected_rotation = FILE_ROTATION_DEFAULTS | rotation_overrides
    file_rotation = {
        name: value for name, value in service["environment"].items() if name in FILE_ROTATION_DEFAULTS
    }
    assert file_rotation == expected_rotation
    variant = compose_filename.removesuffix(".yml").replace(".", "-")
    profile = "overrides" if rotation_overrides else "defaults"
    write_case_evidence(f"app-log-persistence-{variant}-{component}-{profile}", {
        "component": component,
        "compose": compose_filename,
        "host_log_directory": "ROOT_DIR/logs",
        "container_log_directory": log_dir,
        "file_rotation": file_rotation,
        "console_policy": service["logging"],
        "cleanup_verified": True,
    })
