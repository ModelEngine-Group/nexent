# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the CI release switch with the real deployment wrapper and isolated Docker fixture."""

import os
import re
import shutil
import subprocess

import pytest

from .upgrade_support import REPO, create_upgrade_project


BASH = shutil.which("bash") if os.name != "nt" else "C:/Program Files/Git/bin/bash.exe"
SCRIPT = REPO / ".github/scripts/deploy-docker.sh"
SETTINGS = "deploy/env/.env"


@pytest.fixture
def deploy_release(tmp_path):
    workspace, _, trace = create_upgrade_project(tmp_path)
    (tmp_path / "nexent").rmdir()
    (workspace / SETTINGS).unlink()
    (workspace / "deploy/docker/deploy.options").unlink()
    (workspace / "deploy/docker/deploy.sh").touch()
    (workspace / "deploy/docker/compose/docker-compose.yml").touch()
    (workspace / "uninstall.sh").touch()
    template = "deploy/env/.env.example"
    (workspace / template).write_text((REPO / template).read_text(encoding="utf-8") + "\nNEW_SETTING=enabled\n")
    (workspace / "deploy/common/rollback.py").write_text(
        "import sys\nassert sys.argv[1] in ('capture', 'complete', 'skip')\n"
    )
    platform = workspace / "deploy/deploy.sh"
    platform.write_text(
        '[[ "$1" == docker && "$NEXENT_DEPLOY_CONFIG_MODE" == defaults ]] || exit 2\n'
        'shift\n'
        'source "$PWD/deploy/common/common.sh"\n'
        'DEPLOY_OPTIONS_FILE="$PWD/deploy/docker/deploy.options"\n'
        'deployment_prepare_config "$@" || exit 2\n'
        'echo "$DEPLOYMENT_PORT_POLICY $DEPLOYMENT_APP_VERSION $DEPLOYMENT_IMAGE_SOURCE" > resolved\n'
        + platform.read_text()
        + 'exit "${FAIL_APPLICATION:-0}"\n'
    )

    # Use a private Git tree so ignored runner settings cannot enter the release.
    def git(*args):
        return subprocess.check_output(
            ["git", *args], cwd=workspace, text=True,
            env={key: os.environ[key] for key in ("PATH", "SystemRoot", "TEMP", "TMP") if key in os.environ},
        ).strip()

    git("init", "-q")
    git("add", "-f", "deploy", "deploy.sh", "uninstall.sh", "VERSION")
    tree = git("write-tree")

    def run(home, **overrides):
        env = {
            **{key: os.environ[key] for key in ("SystemRoot", "TEMP", "TMP") if key in os.environ},
            "HOME": home.as_posix(),
            "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
            "TRACE": trace.as_posix(),
            "GITHUB_WORKSPACE": workspace.as_posix(),
            "GITHUB_SHA": tree,
            "DEPLOYMENT_MODE": "development",
            "APP_VERSION": "v2",
            "CONTAINERS": "nexent-management nexent",
            "MANAGER_IMAGE": "nexent/nexent-management:v1",
            **overrides,
        }
        return subprocess.run(
            [BASH, SCRIPT.as_posix()], cwd=workspace, env=env, capture_output=True, encoding="utf-8",
            stdin=subprocess.DEVNULL, timeout=30,
        )

    return workspace, run, trace


def test_fresh_releases_generate_distinct_private_mcp_tokens(deploy_release, tmp_path):
    workspace, run, trace = deploy_release
    tokens = set()
    for mode in ("production", "development"):
        home = tmp_path / f"{mode} home"
        home.mkdir()
        result = run(home, DEPLOYMENT_MODE=mode, CONTAINERS="")
        assert result.returncode == 0, result.stdout + result.stderr
        active = home / "nexent"
        assert active.is_symlink() and active.resolve().parent == home / "nexent-releases"
        assert (active / "resolved").read_text().strip() == f"{mode} v2 general"
        assert (active / SETTINGS).stat().st_mode & 0o077 == 0
        settings = (active / SETTINGS).read_text()
        token, = re.findall(r"^NEXENT_MCP_INTERNAL_TOKEN=(.*)$", settings, re.MULTILINE)
        assert re.fullmatch(r"[a-f0-9]{64}", token)
        assert token not in result.stdout + result.stderr
        assert "NEW_SETTING=enabled" in settings
        tokens.add(token)
    assert len(tokens) == 2
    assert trace.read_text().splitlines() == ["install", "install"]
    assert not (workspace / SETTINGS).exists()


def test_missing_original_settings_never_reset_credentials(deploy_release, tmp_path):
    workspace, run, trace = deploy_release
    active = tmp_path / "nexent"
    shutil.copytree(workspace, active)
    result = run(tmp_path, CONTAINERS="")
    assert result.returncode != 0 and "deploy/env/.env" in result.stderr
    assert not trace.read_text() and not (active / SETTINGS).exists()


def test_fresh_install_ignores_runner_files_and_does_not_follow_settings_symlink(deploy_release, tmp_path):
    workspace, run, _ = deploy_release
    local = tmp_path / "local-settings"
    local.write_text("LOCAL_SETTING=private\n")
    (workspace / SETTINGS).symlink_to(local)
    ignored = ["deploy/env/monitoring.env", "deploy/docker/deploy.options", "deploy/docker/.env.generated"]
    for path in ignored:
        (workspace / path).write_text("runner-only")
    result = run(tmp_path, CONTAINERS="")
    assert result.returncode == 0, result.stdout + result.stderr
    assert local.read_text() == "LOCAL_SETTING=private\n"
    active = tmp_path / "nexent"
    assert not (active / SETTINGS).is_symlink()
    assert not any((active / path).exists() for path in ignored)


@pytest.mark.parametrize("settings", [
    "UNRELATED_TOKEN=unrelated\n",
    "NEXENT_MCP_INTERNAL_TOKEN=\n",
    'TOKEN=previous\nexport NEXENT_MCP_INTERNAL_TOKEN=""  # disabled\n',
    "TOKEN=''\n",
])
def test_invalid_saved_token_blocks_deployment_without_modifying_original(deploy_release, tmp_path, settings):
    workspace, run, trace = deploy_release
    active = tmp_path / "nexent"
    shutil.copytree(workspace, active)
    (active / SETTINGS).write_text(settings)
    result = run(tmp_path, CONTAINERS="")
    assert result.returncode != 0 and "NEXENT_MCP_INTERNAL_TOKEN" in result.stderr
    assert not active.is_symlink() and (active / SETTINGS).read_text() == settings
    assert not trace.read_text()


def test_legacy_token_migrates_to_dedicated_key_without_exposing_value(deploy_release, tmp_path):
    workspace, run, _ = deploy_release
    active = tmp_path / "nexent"
    shutil.copytree(workspace, active)
    (active / SETTINGS).write_text('export TOKEN="legacy-value"\n')
    result = run(tmp_path, CONTAINERS="")
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'export NEXENT_MCP_INTERNAL_TOKEN="legacy-value"' in (active / SETTINGS).read_text()
    assert "legacy-value" not in result.stdout + result.stderr


@pytest.mark.parametrize("source", ["runner", "options"])
def test_conflicting_registry_cannot_redirect_verified_images(deploy_release, tmp_path, source):
    workspace, run, trace = deploy_release
    active = tmp_path / "nexent"
    shutil.copytree(workspace, active)
    (active / SETTINGS).write_text("NEXENT_MCP_INTERNAL_TOKEN=custom-key\n")
    if source == "options":
        (active / "deploy/docker/deploy.options").write_text('imageRegistryPrefix: "other.example/repo"\n')
    result = run(tmp_path, CONTAINERS="", IMAGE_REGISTRY_PREFIX="other.example/repo" if source == "runner" else "")
    assert result.returncode != 0 and "registry prefix" in result.stderr
    assert not active.is_symlink() and not trace.read_text()


def test_random_generation_failure_cannot_publish_default_credentials(deploy_release, tmp_path):
    _, run, trace = deploy_release
    openssl = tmp_path / "openssl"
    openssl.write_text("#!/bin/sh\nexit 1\n")
    openssl.chmod(0o755)
    result = run(tmp_path, CONTAINERS="")
    assert result.returncode != 0
    assert not (tmp_path / "nexent").exists() and not trace.read_text()


@pytest.mark.parametrize("failure", ["export", "symlink"])
def test_preparation_failure_leaves_legacy_directory_in_place(deploy_release, tmp_path, failure):
    workspace, run, trace = deploy_release
    active = tmp_path / "nexent"
    shutil.copytree(workspace, active)
    settings = "NEXENT_MCP_INTERNAL_TOKEN=original-key\n"
    (active / SETTINGS).write_text(settings)
    if failure == "symlink":
        link = tmp_path / "ln"
        link.write_text("#!/bin/sh\nexit 1\n")
        link.chmod(0o755)
    overrides = {"GITHUB_SHA": "missing-revision"} if failure == "export" else {}
    result = run(tmp_path, CONTAINERS="", **overrides)
    assert result.returncode != 0 and not trace.read_text()
    assert not active.is_symlink() and (active / SETTINGS).read_text() == settings


@pytest.mark.parametrize("linked", [False, True], ids=["legacy-directory", "symlink"])
@pytest.mark.parametrize("outcome, expected_trace", [
    ("success", ["deploy", "backup", "application"]),
    ("latest", ["deploy", "application"]),
    ("backup", ["deploy", "backup"]),
    ("changed-root", []),
    ("application", ["deploy", "backup", "application"]),
])
def test_upgrade_keeps_original_release_and_only_switches_on_success(
    deploy_release, tmp_path, linked, outcome, expected_trace,
):
    workspace, run, trace = deploy_release
    active = tmp_path / "nexent"
    original = tmp_path / "nexent-releases/previous" if linked else active
    shutil.copytree(workspace, original)
    if linked:
        active.symlink_to(original, target_is_directory=True)
    data = tmp_path / "nexent-development-data"
    data.mkdir()
    settings = f'ROOT_DIR="{data.as_posix()}"\nNEXENT_MCP_INTERNAL_TOKEN=custom-key\nDB_PASSWORD=preserved\n'
    (original / SETTINGS).write_text(settings)
    (original / "deploy/env/monitoring.env").write_text("MONITORING_PROVIDER=phoenix\n")
    options = 'portPolicy: "production"\nimageSource: "mainland"\nimageRegistryPrefix: ""\n'
    (original / "deploy/docker/deploy.options").write_text(options)
    (original / "previous-release").touch()
    result = run(
        tmp_path, DEPLOYMENT_MODE="production" if outcome == "changed-root" else "development",
        FAIL_BACKUP="1" if outcome == "backup" else "0",
        FAIL_APPLICATION="1" if outcome == "application" else "0",
        MANAGER_IMAGE="nexent/nexent-management:latest" if outcome == "latest" else "nexent/nexent-management:v1",
    )
    assert trace.read_text().splitlines() == expected_trace, result.stdout + result.stderr
    assert not (data / ".nexent-upgrade.lock.d").exists()
    if outcome not in ("success", "latest"):
        assert result.returncode != 0
        assert (active / SETTINGS).read_text() == settings
        assert (active / "previous-release").exists()
        return

    assert result.returncode == 0, result.stdout + result.stderr
    assert active.is_symlink() and active.resolve().parent == tmp_path / "nexent-releases"
    assert (active / "resolved").read_text().strip() == "development v2 general"
    assert not (active / "previous-release").exists()
    previous, = (tmp_path / "nexent-releases").rglob("previous-release")
    assert (previous.parent / SETTINGS).read_text() == settings
    snapshots = list((tmp_path / "nexent-backups").glob("upgrade-docker-*/config/.env"))
    assert [path.read_text() for path in snapshots] == ([] if outcome == "latest" else [settings])
    merged = (active / SETTINGS).read_text()
    assert settings in merged and "NEW_SETTING=enabled" in merged
    assert (active / "deploy/env/monitoring.env").read_text() == "MONITORING_PROVIDER=phoenix\n"
    assert (active / "deploy/docker/deploy.options").read_text() == options
    assert "custom-key" not in result.stdout + result.stderr
