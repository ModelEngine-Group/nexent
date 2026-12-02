# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Check the Compose archive mounts without contacting Docker Engine."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest


pytestmark = [pytest.mark.case_id("CHAT-TRAJECTORY-DEPLOYMENT-D5-001"), pytest.mark.stage("D5")]
TRAJECTORY_ROOT = "/mnt/nexent-data/trajectory"
EXTERNAL_ROOT = "/srv/nexent/archive"


@pytest.mark.parametrize("app", ["docker-compose.yml", "docker-compose.prod.yml"], ids=["dev", "prod"])
@pytest.mark.parametrize(
    "override_source", [None, ".env", "monitoring.env", "host"], ids=["default", "dotenv", "monitoring", "host"],
)
def test_trajectory_mounts_use_fixed_container_root(tmp_path, app, override_source):
    docker = shutil.which("docker")
    if not docker:
        pytest.skip("Docker Compose CLI is required to render deployment configuration")
    source_deploy = Path(__file__).resolve().parents[3] / "deploy"
    compose = tmp_path / "deploy/docker/compose"
    compose.mkdir(parents=True)
    for name in (app, "docker-compose-ops.yml"):
        shutil.copyfile(source_deploy / "docker/compose" / name, compose / name)

    env_dir = tmp_path / "deploy/env"
    env_dir.mkdir()
    fixture_env = env_dir / ".env"
    settings = {
        "ROOT_DIR": str(tmp_path / "data"),
        "JWT_SECRET": "compose-render-fixture",
        "NEXENT_POSTGRES_PASSWORD": "compose-render-fixture",
    }
    for variable in ("ELASTICSEARCH_IMAGE", "POSTGRESQL_IMAGE", "NEXENT_WEB_IMAGE", "NEXENT_DATA_PROCESS_IMAGE",
                     "REDIS_IMAGE", "MINIO_IMAGE", "OPENSSH_SERVER_IMAGE"):
        settings[variable] = "example.invalid/unused:fixture"
    if override_source == ".env":
        settings["TRAJECTORY_ROOT_DIR"] = EXTERNAL_ROOT
    fixture_env.write_text("".join(f"{key}={value}\n" for key, value in settings.items()), encoding="utf-8")
    monitoring_settings = f"TRAJECTORY_ROOT_DIR={EXTERNAL_ROOT}\n" if override_source == "monitoring.env" else ""
    (env_dir / "monitoring.env").write_text(monitoring_settings, encoding="utf-8")
    environment = {key: value for key, value in os.environ.items()
                   if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "HOME", "USERPROFILE"}}
    if override_source == "host":
        environment["TRAJECTORY_ROOT_DIR"] = EXTERNAL_ROOT

    result = subprocess.run(
        [docker, "compose", "--env-file", str(fixture_env), "-f", str(compose / app), "config", "--format", "json"],
        cwd=tmp_path, env=environment, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    services = json.loads(result.stdout)["services"]

    source = tmp_path / "data/trajectory"
    for service in ("nexent-config", "nexent-runtime", "nexent-ops"):
        config = services[service]
        configured_root = config["environment"].get("TRAJECTORY_ROOT_DIR")
        mounts = [mount["target"] for mount in config["volumes"]
                  if mount["type"] == "bind" and Path(mount["source"]) == source]
        assert configured_root == TRAJECTORY_ROOT, service
        assert mounts == [TRAJECTORY_ROOT], service
