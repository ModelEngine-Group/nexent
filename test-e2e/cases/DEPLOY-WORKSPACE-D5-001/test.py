# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify the Docker shared workspace's host storage without starting Nexent."""

import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

import pytest
import yaml

from shared.asset_registry import AssetDependencyError
from shared.case_evidence import write_case_evidence
from shared.config import repo_root


CASE_ID = "DEPLOY-WORKSPACE-D5-001"
WORKSPACE_TARGET = "/mnt/nexent/workdir"
SANDBOX_SOURCE = "NEXENT_SANDBOX_DOCKER_WORKSPACE_SOURCE"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D5"), pytest.mark.deploy]


def docker(*args, env=None, check=True):
    if shutil.which("docker") is None:
        raise AssetDependencyError("deployment", "docker", CASE_ID, detail="Docker is required")
    result = subprocess.run(["docker", *args], env=env, capture_output=True, text=True, timeout=25)
    if check:
        assert result.returncode == 0, result.stderr
    return result


def render_workspace(tmp_path, compose_filename):
    source_directory = repo_root() / "deploy/docker/compose"
    compose_dir = tmp_path / "deploy/docker/compose"
    compose_dir.mkdir(parents=True)
    compose_file = compose_dir / compose_filename
    shutil.copyfile(source_directory / compose_filename, compose_file)
    shutil.copyfile(source_directory / "docker-compose-ops.yml", compose_dir / "docker-compose-ops.yml")
    env_dir = tmp_path / "deploy/env"
    env_dir.mkdir()
    for filename in (".env", "monitoring.env"):
        (env_dir / filename).touch()

    env = os.environ.copy()
    env.update({name: "workspace-test:local" for name in (
        "ELASTICSEARCH_IMAGE", "POSTGRESQL_IMAGE", "NEXENT_WEB_IMAGE", "NEXENT_DATA_PROCESS_IMAGE",
        "REDIS_IMAGE", "MINIO_IMAGE", "OPENSSH_SERVER_IMAGE",
    )})
    env.update(ROOT_DIR=str(tmp_path), JWT_SECRET="workspace-test-jwt", NEXENT_POSTGRES_PASSWORD="workspace-test-db")
    assert "volumes" not in yaml.safe_load(compose_file.read_text(encoding="utf-8"))
    render = docker("compose", "--env-file", str(env_dir / ".env"), "-p", "workspace-test",
                    "-f", str(compose_file), "config", "--format", "json", env=env)
    config = json.loads(render.stdout)
    runtime = config["services"]["nexent-runtime"]
    mount, = (entry for entry in runtime["volumes"] if entry["target"] == WORKSPACE_TARGET)
    assert mount["type"] == "bind"
    assert not mount.get("read_only", False)
    sandbox_source = runtime["environment"][SANDBOX_SOURCE]
    assert mount["source"] == sandbox_source == str(tmp_path / "agent-workspace")
    return mount["source"], sandbox_source


def prepare_workspace(root):
    deploy = (repo_root() / "deploy/docker/deploy.sh").read_text(encoding="utf-8")
    definition = re.search(r"^prepare_agent_workspace\(\) \{\n.*?^\}", deploy, re.MULTILINE | re.DOTALL)
    assert definition, "Missing prepare_agent_workspace in the Docker deployment script"
    script = definition.group() + '\numask 077\nROOT_DIR="$1"\nprepare_agent_workspace\n'
    result = subprocess.run(["bash", "-c", script, CASE_ID, str(root)], capture_output=True, text=True, timeout=25)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("compose_filename", ["docker-compose.yml", "docker-compose.prod.yml"])
@pytest.mark.parametrize("root_name", ["root", "root with spaces"])
def test_rendered_workspace_configuration(tmp_path, compose_filename, root_name):
    render_workspace(tmp_path / root_name, compose_filename)


@pytest.mark.parametrize("workspace_state", ["fresh", "existing-0700"])
def test_docker_bind_shares_host_directory(tmp_path, workspace_state):
    if docker("info", check=False).returncode:
        raise AssetDependencyError("deployment", "docker_daemon", CASE_ID, detail="Docker daemon is unavailable")
    image = os.environ.get("NEXENT_GATEWAY_IMAGE", "nexent/nexent-gateway:latest")
    inspect = docker("image", "inspect", "--format", "{{.Id}}", image, check=False)
    if inspect.returncode:
        raise AssetDependencyError("deployment", "gateway_image", CASE_ID, detail="A local Nexent Gateway image is required")
    image_id = inspect.stdout.strip()
    test_id = f"e2e-nexent-workspace-{uuid4().hex}"
    owner = f"com.nexent.test.workspace={test_id}"
    runtime_name = f"{test_id}-runtime"
    sandbox_name = f"{test_id}-sandbox"
    helper_args = ("--network", "none", "--label", owner, "--read-only", "--entrypoint", "/bin/sh")
    sandbox_uid = 1001 if os.getuid() == 1000 else 1000
    container_run_dir = f"{WORKSPACE_TARGET}/runs/run-01"
    with TemporaryDirectory(dir=tmp_path) as directory:
        root = Path(directory)
        runtime_source, sandbox_source = render_workspace(root, "docker-compose.yml")
        workspace = Path(runtime_source)
        private_file = workspace / "private" / "from-existing-install"
        if workspace_state == "existing-0700":
            workspace.mkdir(mode=0o700)
            private_file.parent.mkdir(mode=0o700)
            private_file.write_text("existing input\n", encoding="utf-8")
            private_file.chmod(0o600)

        prepare_workspace(root)
        run_dir = workspace / "runs" / "run-01"
        run_dir.mkdir(parents=True)
        run_dir.parent.chmod(0o711)
        run_dir.chmod(0o777)
        host_file = run_dir / "from-host"
        host_file.write_text("host input\n", encoding="utf-8")
        host_file.chmod(0o644)
        try:
            docker("run", "-d", "--name", runtime_name, *helper_args,
                   "--user", f"{os.getuid()}:{os.getgid()}", "--mount",
                   f"type=bind,source={runtime_source},target={WORKSPACE_TARGET}", image_id, "-c", "sleep 120")
            docker("exec", "-w", container_run_dir, runtime_name, "/bin/sh", "-ec",
                   "umask 022; "
                   "test \"$(cat from-host)\" = 'host input'; echo 'runtime output' > from-runtime")
            docker("run", "--name", sandbox_name, *helper_args, "--user", f"{sandbox_uid}:{sandbox_uid}", "--mount",
                   f"type=bind,source={sandbox_source},target={WORKSPACE_TARGET}", image_id,
                   "-ec", 'test "$(id -u)" -ne 0; test "$(id -u)" != "$(stat -c %u "$1")"; '
                   'if ls -A "$1" >/dev/null 2>&1; then echo "Workspace root listing succeeded" >&2; exit 1; fi; '
                   'cd "$2"; umask 022; '
                   'test "$(cat from-host)" = "host input"; '
                   'test "$(cat from-runtime)" = "runtime output"; echo "sandbox output" > from-sandbox',
                   "sandbox-workspace-test", WORKSPACE_TARGET, container_run_dir)
            result = docker("exec", "-w", container_run_dir, runtime_name, "cat", "from-sandbox")
            assert result.stdout == "sandbox output\n"
            assert (run_dir / "from-runtime").read_text(encoding="utf-8") == "runtime output\n"
            assert (run_dir / "from-sandbox").read_text(encoding="utf-8") == "sandbox output\n"
            assert stat.S_IMODE(workspace.stat().st_mode) == 0o711
            if workspace_state == "existing-0700":
                assert stat.S_IMODE(private_file.parent.stat().st_mode) == 0o700
                assert stat.S_IMODE(private_file.stat().st_mode) == 0o600
                assert private_file.read_text(encoding="utf-8") == "existing input\n"
            for container_name in (runtime_name, sandbox_name):
                result = docker("inspect", "--format", "{{json .Mounts}}", container_name)
                mounts = json.loads(result.stdout)
                mount, = (entry for entry in mounts if entry["Destination"] == WORKSPACE_TARGET)
                assert mount["Type"] == "bind" and mount["RW"]
                assert all(entry["Type"] != "volume" for entry in mounts)
        finally:
            containers = docker("ps", "-aq", "--filter", f"label={owner}").stdout.splitlines()
            if containers:
                docker("rm", "-fv", *containers)
            assert not docker("ps", "-aq", "--filter", f"label={owner}").stdout.strip()
    assert not Path(directory).exists()
    write_case_evidence(f"docker-workspace-host-storage-{workspace_state}", {
        "workspace_state": workspace_state, "workspace_mode": "0711", "sandbox_uid": sandbox_uid,
        "host_round_trip": True, "sandbox_root_listing_denied": True, "cleanup_verified": True,
    })
