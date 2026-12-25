# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Upgrade gates exercised without accessing an installed deployment."""

import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

from .test_workbench_publication import REPO, run_shell, shell_function


@pytest.fixture()
def project(tmp_path):
    root = tmp_path / "target"
    (root / "deploy/common").mkdir(parents=True)
    for name in ("deploy.sh", "VERSION", "deploy/common/common.sh", "deploy/common/upgrade.sh",
                 "deploy/common/upgrade_lock.py"):
        if (REPO / name).is_file():
            shutil.copy2(REPO / name, root / name)
    # The recovery adapter has its own daemon and storage fixtures.
    (root / "deploy/common/rollback.py").write_text(
        "import sys\nassert sys.argv[1] in ('capture', 'complete')\n"
    )
    (root / "deploy/env").mkdir()
    (root / "deploy/env/.env").write_text("ROOT_DIR=../data\n")
    (root / "deploy/env/.env.example").write_text("NEW_SETTING=enabled\n")
    (root / "deploy/docker/compose").mkdir(parents=True)
    (root / "deploy/docker/data").mkdir()
    (tmp_path / "nexent").mkdir()
    (root / "deploy/docker/deploy.options").write_text("original\n")
    (root / "deploy/docker/backup.sh").write_text(
        'echo backup >> "$TRACE"\n'
        'test -r "$NEXENT_BACKUP_ENV_FILE" || exit 2\n'
        'exit "${FAIL_BACKUP:-0}"\n'
    )
    (root / "deploy/deploy.sh").write_text(
        'if [ -z "${NEXENT_UPGRADE_DIR:-}" ]; then echo install >> "$TRACE"; exit 0; fi\n'
        'echo deploy >> "$TRACE"\n'
        'source "$PWD/deploy/common/common.sh"\n'
        'DEPLOY_ROOT="$PWD/deploy"; source "$PWD/deploy/common/upgrade.sh"\n'
        'upgrade_backup docker || exit 1\n'
        'echo application >> "$TRACE"\n'
    )
    fake = tmp_path / "docker"
    fake.write_text(r'''#!/bin/bash
case "$*" in
  "ps -a --format "*) [ "${PS_ERROR:-}" != yes ] || exit 2; echo "${CONTAINERS-nexent-config nexent}" ;;
  "volume ls "*) echo "${VOLUMES:-}" ;;
  *State.Status*)
    [ "${INSPECT_ERROR:-}" != yes ] || exit 2
    state="${CONFIG_STATE-running:healthy}"
    case "$*" in
      *State.Health*) echo "$state" ;;
      *) echo "${state%%:*}" ;;
    esac ;;
  *Running*) echo true ;;
  *Config.Image*) [ "${IMAGE_ERROR:-}" != yes ] || exit 2; echo "${MANAGER_IMAGE-old-image}" ;;
  create*|rm*) echo "unexpected container operation" >> "$TRACE"; exit 1 ;;
  *) echo old-image ;;
esac
''')
    fake.chmod(0o755)
    trace = tmp_path / "trace"
    trace.touch()
    env = dict(os.environ, HOME=str(tmp_path), PATH=f"{tmp_path}:{root}:{os.environ['PATH']}", TRACE=str(trace))
    return root, env, trace


def invoke(project, *args, target="docker"):
    root, env, _ = project
    return subprocess.run(["bash", "deploy.sh", target, *args], cwd=root,
                          capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=15)


@pytest.mark.parametrize("extra", [
    ["--backup-dir"], ["--direct-upgrade"], ["--root-dir", "/new"],
    ["--reuse-from"], ["--reuse-from", ""], ["--reuse-from", "--defaults"],
])
def test_invalid_upgrade_never_deploys_or_merges_env(project, extra):
    root, _, trace = project
    result = invoke(project, *extra)
    assert result.returncode != 0
    assert not trace.read_text()
    assert "NEW_SETTING" not in (root / "deploy/env/.env").read_text()


@pytest.mark.parametrize("stage", ["capture", "complete"])
def test_recovery_failure_is_visible_and_logged_before_migration(project, stage):
    root, _, trace = project
    (root / "deploy/common/rollback.py").write_text(
        f"import sys\nif sys.argv[1] == '{stage}': sys.exit('Recovery error: {stage} failed')\n"
    )
    result = invoke(project)
    assert result.returncode != 0 and "application" not in trace.read_text()
    log, = (root / "logs/deploy").glob("deploy-*.log")
    error = f"Recovery error: {stage} failed"
    assert error in result.stdout + result.stderr
    assert error in log.read_text()


def test_backup_failure_blocks_migration_and_retry_keeps_original(project, tmp_path):
    root, env, trace = project
    env["DEPLOYMENT_LANG"] = "zh"
    folder = tmp_path / "backup space"
    args = ["--backup-dir", str(folder)]
    env["FAIL_BACKUP"] = "3"
    failed = invoke(project, *args)
    assert failed.returncode != 0 and "application" not in trace.read_text()
    assert "backup" in trace.read_text()
    assert not (root / "deploy/docker/data/.nexent-upgrade.lock.d").exists()
    first, = folder.glob("upgrade-*/config/.env")
    assert first.read_text() == "ROOT_DIR=../data\n"
    assert (root / "deploy/env/.env").read_text() == first.read_text()
    assert (first.parent.parent / "progress.log").read_text().endswith("result=failed\n")
    assert (first.parent / "deploy.options").read_text() == "original\n"
    assert (first.parent / "images.txt").read_text().strip() == "old-image"
    env["FAIL_BACKUP"] = "0"
    success = invoke(project, *args)
    assert success.returncode == 0, success.stderr
    assert "备份期间写入可能导致数据不一致" in success.stderr
    assert trace.read_text().splitlines() == ["deploy", "backup", "deploy", "backup", "application"]
    assert first.read_text() == "ROOT_DIR=../data\n"
    assert len(list(folder.glob("upgrade-*"))) == 2
    assert any("pending-manual-verification" in file.read_text() for file in folder.glob("upgrade-*/progress.log"))


@pytest.mark.parametrize("failure", ["bootstrap", "activate", "verify"])
def test_upgrade_restores_settings_only_before_activation(project, failure):
    root, env, _ = project
    env["FAIL_AT"] = failure
    with (root / "deploy/deploy.sh").open("a") as script:
        script.write(r'''
printf 'ROOT_DIR=../data\nNEW_SETTING=updated\n' > "$DEPLOY_ROOT/env/.env"
deployment_upgrade_local_accounts() { return 0; }
bootstrap() { [ "$FAIL_AT" != bootstrap ]; }
activate() { [ "$FAIL_AT" != activate ]; }
upgrade_application docker bootstrap activate || exit 1
NEXENT_UPGRADE_VERIFY_SCRIPT=false upgrade_verify docker || exit 1
''')
    result = invoke(project)
    assert result.returncode != 0
    progress, = (root.parent / "nexent-backups").glob("upgrade-docker-*/progress.log")
    lines = progress.read_text().splitlines()
    assert lines[-1] == "result=failed"
    assert int(lines[-2].split()[0]) == {"bootstrap": 4, "activate": 5, "verify": 6}[failure]
    settings = (root / "deploy/env/.env").read_text()
    assert ("NEW_SETTING=updated" in settings) == (failure != "bootstrap")


def test_backup_inside_bind_mount_rejected_before_config_copy(project):
    root, _, trace = project
    archive = root / "deploy/docker/data/backup"
    result = invoke(project, "--backup-dir", str(archive))
    assert result.returncode != 0
    assert not list(archive.glob("upgrade-*"))
    assert not trace.read_text()


@pytest.mark.parametrize("fail", [False, True])
def test_latest_keeps_upgrade_mode_without_saving_config(project, tmp_path, fail):
    root, env, trace = project
    old = tmp_path / "original"
    shutil.copytree(root, old)
    (root / "deploy/env/.env").unlink()
    (root / "deploy/common/rollback.py").write_text(
        "import os, sys\nfrom pathlib import Path\n"
        "assert sys.argv[1:3] == ['skip', 'docker']\n"
        "work = Path(os.environ['NEXENT_UPGRADE_DIR'])\n"
        "assert not (work / 'config').exists()\n"
        "Path(os.environ['TRACE'] + '.work').write_text(str(work))\n"
    )
    if fail:
        with (root / "deploy/deploy.sh").open("a") as deploy:
            deploy.write('exit 1\n')
    env.update(MANAGER_IMAGE="registry:5000/app:latest@sha256:" + "a" * 64, FAIL_BACKUP="1", DEPLOYMENT_LANG="zh")
    archive = tmp_path / "ignore this destination"
    result = invoke(project, "--reuse-from", str(old), "--backup-dir", str(archive))
    assert (result.returncode != 0) == fail, result.stdout + result.stderr
    assert "latest" in result.stderr and "回退" in result.stderr
    assert trace.read_text().splitlines() == ["deploy", "application"]
    assert not archive.exists()
    assert not Path(trace.with_suffix(".work").read_text()).exists()
    assert not (old / "deploy/docker/data/.nexent-upgrade.lock.d").exists()
    assert str(old / "deploy/docker/data") in (root / "deploy/env/.env").read_text()


@pytest.mark.parametrize("image", ["app:dev-latest", "registry:5000/app", "app@sha256:abcd", "app:LATEST"])
def test_only_explicit_latest_skips_backup(project, image):
    _, env, trace = project
    env.update(MANAGER_IMAGE=image, NEXENT_UPGRADE_SKIP_BACKUP="true")
    result = invoke(project)
    assert result.returncode == 0, result.stderr
    assert trace.read_text().splitlines() == ["deploy", "backup", "application"]


def test_reused_settings_cannot_opt_a_release_out_of_backup(project, tmp_path):
    root, _, trace = project
    old = tmp_path / "previous release"
    shutil.copytree(root, old)
    with (old / "deploy/env/.env").open("a") as settings:
        settings.write("NEXENT_UPGRADE_SKIP_BACKUP=true\n")
    # Platform entrypoints source settings after loading the upgrade helpers.
    deploy = root / "deploy/deploy.sh"
    deploy.write_text(deploy.read_text().replace(
        "upgrade_backup docker", 'source "$DEPLOY_ROOT/env/.env"\nupgrade_backup docker'
    ))
    result = invoke(project, "--reuse-from", str(old))
    assert result.returncode == 0, result.stderr
    assert trace.read_text().splitlines() == ["deploy", "backup", "application"]


@pytest.mark.parametrize("query", [{"IMAGE_ERROR": "yes"}, {"MANAGER_IMAGE": ""}, {"MANAGER_IMAGE": "a:v1\nb:latest"}])
def test_unknown_management_image_aborts_and_unlocks(project, tmp_path, query):
    root, env, trace = project
    env.update(query)
    result = invoke(project)
    assert result.returncode != 0 and not trace.read_text()
    assert not (root / "deploy/docker/data/.nexent-upgrade.lock.d").exists()
    assert not (tmp_path / "nexent-backups").exists()
    assert "NEW_SETTING" not in (root / "deploy/env/.env").read_text()


def test_upgrade_help_does_not_require_a_running_application(project):
    root, _, trace = project
    (root / "deploy/env/.env").unlink()
    result = invoke(project, "--help")
    assert result.returncode == 0
    assert "--backup-dir PATH" in result.stdout and "nexent-backups" in result.stdout
    assert not trace.read_text()


@pytest.mark.parametrize("offline", [False, True], ids=["source", "offline"])
def test_reuse_preserves_original_relative_mount_and_package(project, tmp_path, offline):
    root, _, trace = project
    old = tmp_path / "previous release"
    shutil.copytree(root, old)
    original = (old / "deploy/env/.env").read_text()
    entry = root / "deploy.sh"
    if offline:
        entry.write_text(entry.read_text().replace(
            'DEPLOY_WRAPPER_DEFAULT_CONFIG_MODE=""', 'DEPLOY_WRAPPER_DEFAULT_CONFIG_MODE="defaults"'
        ))
    (root / "deploy/env/.env").unlink()
    (root / "load-images.sh").write_text('echo load >> "$TRACE"\n')
    folder = tmp_path / "archive"
    image_args = ["--load-images"] if offline else []
    result = invoke(project, "--backup-dir", str(folder), "--reuse-from", str(old), *image_args)
    assert result.returncode == 0, result.stdout + result.stderr
    assert trace.read_text().splitlines() == (["load"] if offline else []) + ["deploy", "backup", "application"]
    assert (old / "deploy/env/.env").read_text() == original
    assert str(old / "deploy/docker/data") in (root / "deploy/env/.env").read_text()
    saved, = folder.glob("upgrade-*/config/.env")
    assert saved.read_text() == original


@pytest.mark.parametrize("platform", ["docker", "kubernetes"])
@pytest.mark.parametrize("failure", ["", "accounts", "bootstrap", "activate"])
def test_common_upgrade_orders_writers_and_stops_at_failure(platform, failure, tmp_path):
    source = REPO / "deploy/common/upgrade.sh"
    result = run_shell(f'source "{source}" || exit\n' + r'''
deployment_log() { echo "$1" >&2; }
deployment_run_logged() { "$@"; }
deployment_upgrade_local_accounts() {
  [ "$#" = 2 ] && [ "$1" = "$PLATFORM" ] && [ "$2" = tenant-ns ] || return 1
  echo accounts
  [ "$FAIL" != accounts ]
}
bootstrap() { echo bootstrap; [ "$FAIL" != bootstrap ]; }
activate() { echo activate; [ "$FAIL" != activate ]; }
upgrade_application "$PLATFORM" bootstrap activate && upgrade_verify "$PLATFORM"
''', dict(os.environ, FAIL=failure, PLATFORM=platform, NAMESPACE="tenant-ns", NEXENT_UPGRADE_DIR=str(tmp_path),
         NEXENT_UPGRADE_VERIFY_SCRIPT=""))
    expected = ["accounts", "bootstrap", "activate"]
    assert result.stdout.splitlines() == (expected[:expected.index(failure) + 1] if failure else expected)
    assert (result.returncode != 0) == bool(failure)
    last = {"accounts": 4, "bootstrap": 4, "activate": 5, "": 6}[failure]
    stages = (tmp_path / "progress.log").read_text().splitlines()
    assert [int(line.split()[0]) for line in stages] == list(range(4, last + 1))
    labels = [line.split()[1] for line in result.stderr.splitlines() if line.startswith("[upgrade ")]
    assert labels == [f"{stage}/6]" for stage in range(4, last + 1)]


def test_online_bootstrap_renders_only_private_inputs_and_job(tmp_path):
    chart = REPO / "deploy/k8s/helm/nexent"
    run_id = "c002868d-d3cf-4f72-a55e-f74c4c8aa705"
    script = shell_function("k8s", "helm_application_chart") + "\n" + shell_function(
        "k8s", "render_upgrade_job"
    ) + r'''
APPLICATION_RELEASE_NAME=nexent
APPLICATION_CHART_DIR=$1
NAMESPACE=nexent
SANDBOX_POLICY_ARGS=(--set global.sandboxNetworkPolicyVerified=true)
RUNTIME_REPLICAS=1
K8S_WAIT_TIMEOUT_SECONDS=60
ENABLE_OPENSSH=false
GENERATED_VALUES=$2
GENERATED_RUNTIME_VALUES=$2
GENERATED_PERSISTENCE_VALUES=$2
GENERATED_SECRETS_VALUES=$2
render_upgrade_job "$3"
'''
    values = tmp_path / "values.yaml"
    values.write_text("nexent-common:\n  secrets:\n    jwtSecret: fixture\n")
    result = subprocess.run(
        ["bash", "-c", script, "render", str(chart), str(values), run_id],
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    job, = [doc for doc in docs if doc["kind"] == "Job"]
    assert len(docs) == 6
    assert all(doc["kind"] in {"Job", "Secret", "ConfigMap"} for doc in docs)
    names = {doc["metadata"]["name"] for doc in docs}
    assert all(run_id in name for name in names)
    pod = job["spec"]["template"]["spec"]
    config = pod["containers"][0]
    for source in config["envFrom"]:
        assert next(iter(source.values()))["name"] in names
    for env in config["env"]:
        if "valueFrom" in env:
            assert env["valueFrom"]["configMapKeyRef"]["name"] in names
    assert next(vol["configMap"]["name"] for vol in pod["volumes"] if "configMap" in vol) in names
    assert any(vol.get("persistentVolumeClaim", {}).get("claimName") == "nexent-workspace" for vol in pod["volumes"])
    assert "system.initialize && python -m management.services.agent.system.release" in config["command"][-1]


def test_existing_upgrade_lock_is_never_released_by_a_contender(project, tmp_path, monkeypatch):
    root, _, trace = project
    old = tmp_path / "other checkout"
    shutil.copytree(root, old)
    data = old / "deploy/docker/data"
    owner = data / ".nexent-upgrade.lock.d/owner.json"
    monkeypatch.syspath_prepend(str(REPO / "deploy/common"))
    monkeypatch.syspath_prepend(str(REPO / "deploy/docker"))
    docker = importlib.import_module("rollback_docker")
    with docker.lock(data):
        saved = owner.read_bytes()
        assert json.loads(saved)["operation"] == "rollback"
        for archive in (tmp_path / "backup", tmp_path / "different backup"):
            result = invoke(project, "--backup-dir", str(archive), "--reuse-from", str(old))
            assert result.returncode != 0 and "upgrade or rollback" in result.stderr
            assert not list(archive.glob("upgrade-*"))
            assert owner.read_bytes() == saved
        assert not trace.read_text()
        assert "NEW_SETTING" not in (root / "deploy/env/.env").read_text()
    assert not owner.parent.exists()
    assert invoke(project, "--reuse-from", str(old)).returncode == 0
    assert not owner.parent.exists()


def test_upgrade_holds_lock_in_platform_script_then_releases_it(project):
    root, env, trace = project
    data = root / "deploy/docker/data"
    (data / ".nexent-upgrade.lock").touch()
    lock = data / ".nexent-upgrade.lock.d"
    env["CHECK_LOCK"] = str(lock)
    with (root / "deploy/deploy.sh").open("a") as script:
        script.write('cp "$CHECK_LOCK/owner.json" "$TRACE.owner" || exit 1\n')
    result = invoke(project)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "application" in trace.read_text()
    owner = json.loads(trace.with_suffix(".owner").read_text())
    assert owner["operation"] == "upgrade" and owner["pid"] > 0
    assert owner["token"] and owner["hostname"] and owner["started_at"]
    assert not lock.exists()


def test_interrupt_releases_upgrade_lock_before_retry(project):
    root, _, trace = project
    lock = root / "deploy/docker/data/.nexent-upgrade.lock.d"
    # Interrupt the wrapper itself just after the recovery snapshot, before starting the platform script.
    with (root / "deploy/common/common.sh").open("a") as script:
        script.write("""
deployment_ensure_root_env() {
  test -f "$UPGRADE_DATA_DIR/.nexent-upgrade.lock.d/owner.json" || exit 2
  kill -INT "$$"
}
""")
    result = invoke(project)
    assert result.returncode == 1 and not trace.read_text()
    assert not lock.exists()
    shutil.copy2(REPO / "deploy/common/common.sh", root / "deploy/common/common.sh")
    assert invoke(project).returncode == 0


def test_upgrade_rejects_symlink_lock_before_changing_settings(project, tmp_path):
    root, _, trace = project
    foreign = tmp_path / "unrelated"
    foreign.mkdir()
    (foreign / "owner.json").write_text("untouched")
    lock = root / "deploy/docker/data/.nexent-upgrade.lock.d"
    lock.symlink_to(foreign, target_is_directory=True)
    result = invoke(project)
    assert result.returncode != 0 and not trace.read_text()
    assert "Invalid upgrade lock" in result.stderr
    assert lock.is_symlink() and (foreign / "owner.json").read_text() == "untouched"
    assert "NEW_SETTING" not in (root / "deploy/env/.env").read_text()


@pytest.mark.parametrize("configured", [True, False])
def test_fresh_install_skips_backup_even_with_saved_settings(project, tmp_path, configured):
    root, env, trace = project
    env["CONTAINERS"] = "unrelated another-project"
    if not configured:
        (root / "deploy/env/.env").unlink()
    result = invoke(project)
    assert result.returncode == 0, result.stderr
    assert trace.read_text() == "install\n"
    assert not (tmp_path / "nexent-backups").exists()


@pytest.mark.parametrize("manager", ["nexent-config", "nexent-management"])
@pytest.mark.parametrize("health", ["healthy", "starting", "unhealthy", ""])
def test_active_config_runs_upgrade_with_default_destination(project, tmp_path, manager, health):
    _, env, trace = project
    env.update(CONTAINERS=f"{manager} nexent", CONFIG_STATE=f"running:{health}")
    result = invoke(project)
    assert result.returncode == 0, result.stderr
    assert trace.read_text().splitlines() == ["deploy", "backup", "application"]
    snapshot, = (tmp_path / "nexent-backups").glob("upgrade-docker-*/config/.env")
    assert snapshot.read_text() == "ROOT_DIR=../data\n"


def test_missing_home_requires_explicit_destination(project):
    _, env, trace = project
    env.pop("HOME")
    result = invoke(project)
    assert result.returncode != 0 and not trace.read_text()
    assert "--backup-dir" in result.stderr


@pytest.mark.parametrize("state", [
    {"CONTAINERS": "nexent-config another-project"},
    {"CONTAINERS": "nexent-management another-project"},
    {"CONTAINERS": "nexent-config nexent\nnexent-management nexent"},
    {"CONTAINERS": "", "VOLUMES": "nexent_pgdata nexent"},
    {"CONTAINERS": "nexent-postgresql nexent", "VOLUMES": "nexent_pgdata"},
    {"CONFIG_STATE": "exited:"}, {"CONFIG_STATE": "paused:healthy"},
    {"CONFIG_STATE": "restarting:starting"}, {"CONFIG_STATE": ""},
    {"PS_ERROR": "yes"}, {"INSPECT_ERROR": "yes"},
])
def test_uncertain_docker_state_blocks_before_loading_images(project, tmp_path, state):
    root, env, trace = project
    env.update(state)
    (root / "load-images.sh").write_text('echo load >> "$TRACE"\n')
    result = invoke(project, "--load-images")
    assert result.returncode != 0
    assert not trace.read_text()
    assert not (tmp_path / "nexent-backups").exists()
    assert "NEW_SETTING" not in (root / "deploy/env/.env").read_text()


@pytest.mark.parametrize(("source", "containers"), [
    ("default", ""), ("saved", ""), ("explicit", ""), ("legacy", ""), ("reuse", ""),
    pytest.param("saved", "nexent-web nexent", id="web-only"),
    pytest.param("saved", "nexent-postgresql nexent\nnexent-redis nexent\n"
                 "nexent-minio nexent\nnexent-elasticsearch nexent", id="infrastructure-only"),
])
def test_docker_install_reuses_retained_directory(project, tmp_path, source, containers):
    root, env, trace = project
    env["CONTAINERS"] = containers
    settings = root / "deploy/env/.env"
    data = root / "deploy/docker/data"
    args = []
    if source == "default":
        settings.unlink()
        data = tmp_path / "nexent-data"
    elif source == "explicit":
        data = tmp_path / "custom data"
        args = ["--root-dir", str(data)]
    elif source == "legacy":
        (root / "docker").mkdir()
        settings.rename(root / "docker/.env")
    elif source == "reuse":
        old = tmp_path / "previous release"
        shutil.copytree(root, old)
        data = old / "deploy/docker/data"
        args = ["--reuse-from", str(old)]
    marker = data / "postgresql/data/PG_VERSION"
    marker.parent.mkdir(parents=True)
    marker.write_text("15")
    result = invoke(project, *args)
    assert result.returncode == 0, result.stdout + result.stderr
    assert trace.read_text() == "install\n"
    assert "or residual data" not in result.stdout
    assert marker.read_text() == "15"
    assert not (tmp_path / "nexent-backups").exists()
    if source == "reuse":
        assert str(data) in settings.read_text()
        assert (old / "deploy/env/.env").read_text() == "ROOT_DIR=../data\n"
    elif source == "legacy":
        assert "ROOT_DIR=../data" in settings.read_text()


@pytest.mark.parametrize("conflict", ["file", "dangling-link", "upgrade-lock"])
def test_docker_install_rejects_invalid_or_busy_directory(project, tmp_path, conflict):
    root, env, trace = project
    env["CONTAINERS"] = "nexent-postgresql nexent" if conflict == "upgrade-lock" else ""
    data = tmp_path / "old data"
    if conflict == "file":
        data.write_text("keep")
    elif conflict == "dangling-link":
        data.symlink_to(tmp_path / "absent")
    else:
        lock = data / ".nexent-upgrade.lock.d"
        lock.mkdir(parents=True)
        (lock / "owner.json").write_text("keep")
    result = invoke(project, "--root-dir", str(data))
    assert result.returncode != 0 and not trace.read_text()
    assert (root / "deploy/env/.env").read_text() == "ROOT_DIR=../data\n"
    if conflict == "upgrade-lock":
        assert "lock" in result.stderr and (lock / "owner.json").read_text() == "keep"


@pytest.mark.parametrize("state", ["empty", "retained", "file"])
def test_interactive_data_directory_is_checked_before_persisting(project, state):
    root, env, _ = project
    data = root / "selected"
    if state == "file":
        data.touch()
    else:
        data.mkdir()
    if state == "retained":
        (data / ".retained").write_text("keep")
    env_file = root / "deploy/env/.env"
    env_file.write_text("")
    env.update(DEPLOY_ROOT=str(root / "deploy"), ROOT_ENV_FILE=str(env_file), DOCKER_DEPLOY_CALLER_DIR=str(root))
    functions = ("is_windows_env", "resolve_docker_root_dir", "configure_root_dir_from_env", "update_env_var")
    script = "\n".join(shell_function("docker", name) for name in functions)
    # Supply the same input as an interactive terminal without a platform-specific PTY.
    result = run_shell(script.replace("[ -t 0 ]", "true") + r'''
persist_log_dir() { :; }
prepare_log_dir_on_host() { :; }
configure_root_dir_from_env <<< "selected"
''', env)
    assert (result.returncode == 0) == (state != "file"), result.stderr
    assert (str(data) in env_file.read_text()) == (state != "file")
    if state == "retained":
        assert (data / ".retained").read_text() == "keep"


@pytest.fixture()
def cluster(project):
    root, env, trace = project
    for cmd, body in {
        "helm": """
[ "$1" = list ] || { echo mutation >> "$TRACE"; exit 1; }
[ "${HELM_ERROR:-}" != yes ] || exit 2
case "$*" in
  *--deployed*) echo "${DEPLOYED:-}" ;;
  *) echo "${INACTIVE:-}" ;;
esac
""",
        "kubectl": """
case "$*" in
  "get deployment nexent-config "*) echo "${CONFIG:-}" ;;
  "get deployments,pvc "*) echo "${RESOURCES:-}" ;;
  "get pv "*) [ "${PV_ERROR:-}" != yes ] || exit 2; echo "${PV:-}" ;;
  *) echo mutation >> "$TRACE"; exit 1 ;;
esac
""",
    }.items():
        (root / cmd).write_text("#!/bin/bash\n" + body)
        (root / cmd).chmod(0o755)
    return project


@pytest.mark.parametrize("state", [
    {"INACTIVE": "nexent"}, {"HELM_ERROR": "yes"}, {"PV_ERROR": "yes"},
    {"RESOURCES": "PersistentVolumeClaim|nexent-workspace|nexent"},
    {"RESOURCES": "Deployment|nexent-runtime|nexent"},
    {"PV": "pvc-123|nexent|nexent-workspace|Released"},
    {"PV": "nexent-workspace-pv|||Available"},
    {"DEPLOYED": "nexent", "CONFIG": "nexent:nexent:1:0"},
    {"DEPLOYED": "nexent", "CONFIG": "other:nexent:1:1"},
    {"DEPLOYED": "nexent", "CONFIG": ""},
])
def test_k8s_incomplete_or_unreadable_state_never_mutates(cluster, state):
    root, env, trace = cluster
    env.update(state)
    result = invoke(cluster, target="k8s")
    assert result.returncode != 0
    assert not trace.read_text()
    assert "NEW_SETTING" not in (root / "deploy/env/.env").read_text()


@pytest.mark.parametrize("args", [[], ["--direct-upgrade"], ["--release-scope", "infrastructure"]])
def test_clean_cluster_or_explicit_scope_uses_regular_platform_path(cluster, args):
    _, env, trace = cluster
    if args:
        env["HELM_ERROR"] = "yes"
    result = invoke(cluster, *args, target="k8s")
    assert result.returncode == 0, result.stderr
    assert trace.read_text() == "install\n"


def test_repeated_docker_root_option_keeps_original_mount(project, tmp_path):
    root, _, trace = project
    data = root / "deploy/docker/data"
    archive = tmp_path / "absolute backup"
    result = invoke(project, "--root-dir", str(data), f"--backup-dir={archive}")
    assert result.returncode == 0, result.stderr
    assert trace.read_text().splitlines() == ["deploy", "backup", "application"]
    assert len(list(archive.glob("upgrade-docker-*"))) == 1
    assert not (tmp_path / "nexent-backups").exists()


@pytest.mark.parametrize("upgrade", [False, True])
def test_legacy_user_directory_is_ignored(project, tmp_path, upgrade):
    root, env, trace = project
    legacy = tmp_path / "nexent"
    marker = legacy / "workdir"
    marker.write_text("keep")
    if upgrade:
        (root / "deploy/env/.env").write_text("ROOT_DIR=../data\nNEXENT_USER_DIR=../missing\n")
    else:
        env["CONTAINERS"] = ""
    result = invoke(project)
    assert result.returncode == 0, result.stderr
    assert trace.read_text().splitlines() == (["deploy", "backup", "application"] if upgrade else ["install"])
    assert marker.read_text() == "keep"
    assert not (root / "deploy/docker/missing").exists()


def test_application_can_be_installed_after_infrastructure(cluster):
    _, env, trace = cluster
    env.update(DEPLOYED="nexent-infrastructure",
               RESOURCES="Deployment|nexent-postgresql|nexent-infrastructure\n"
                         "PersistentVolumeClaim|nexent-postgresql|nexent-infrastructure",
               PV="pvc-123|nexent|nexent-postgresql|Bound")
    result = invoke(cluster, "--release-scope", "nexent", target="k8s")
    assert result.returncode == 0, result.stderr
    assert trace.read_text() == "install\n"


@pytest.mark.parametrize("phase", ["Bound", "Released"])
def test_explicit_external_storage_allows_only_attached_claims(cluster, phase):
    _, env, trace = cluster
    env.update(RESOURCES="PersistentVolumeClaim|prod-nexent-workspace|",
               PV=f"pvc-123|nexent|prod-nexent-workspace|{phase}")
    result = invoke(cluster, "--persistence-mode", "existing", "--existing-claim-prefix", "prod", target="k8s")
    assert (result.returncode == 0) == (phase == "Bound"), result.stderr
    assert trace.read_text() == ("install\n" if phase == "Bound" else "")


@pytest.mark.parametrize("prefix,claim,allowed", [
    ("", "nexent-workspace", True),
    ("", "nexent-postgresql", True),
    ("prod", "nexent-trajectory", True),
    ("prod", "nexent-memory-plugins", True),
    ("prod", "nexent-workspace", False),
    ("prod", "prod-nexent-unexpected", False),
])
def test_existing_storage_honors_chart_claim_names(cluster, prefix, claim, allowed):
    _, env, trace = cluster
    env.update(RESOURCES=f"PersistentVolumeClaim|{claim}|", PV=f"pvc-123|nexent|{claim}|Bound")
    options = ["--existing-claim-prefix", prefix] if prefix else []
    result = invoke(cluster, "--persistence-mode", "existing", *options, target="k8s")
    assert (result.returncode == 0) == allowed, result.stderr
    assert trace.read_text() == ("install\n" if allowed else "")
