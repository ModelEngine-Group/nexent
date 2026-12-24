# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Selective pre-upgrade backups, with local files and isolated platform commands."""

import os
import shutil
import subprocess

import pytest
import yaml

from .test_workbench_publication import BASH, REPO, run_shell, shell_function


@pytest.mark.parametrize("failure", [
    "", "legacy", "missing", "stopped", "selected-gone", "stream", "incomplete", "wrong-mount", "wsl", "wsl-wrong-mount",
    "git-bash", "git-bash-wrong-mount",
])
def test_docker_backup_uses_physical_stream_and_preserves_selected_layout(tmp_path, failure):
    root = tmp_path / "old data"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    for name in ["postgresql/data", "skills", "project-config", "nginx/ssl", "trajectory", "volumes/db/data",
                 "elasticsearch", "redis", "minio", "agent-workspace", "logs"]:
        path = root / name
        path.mkdir(parents=True)
        (path / ".sentinel").write_text(name)
    env = tmp_path / "deployment.env"
    env.write_text(f'ROOT_DIR="{root}"\nNEXENT_USER_DIR="{workspace}"\n')
    pg = tmp_path / "pg"
    (pg / "global").mkdir(parents=True)
    for name in ["PG_VERSION", "global/pg_control", "backup_label", "backup_manifest"]:
        (pg / name).write_text(name)
    if failure == "incomplete":
        (pg / "backup_manifest").unlink()
    docker = tmp_path / "docker"
    docker.write_text(r"""#!/usr/bin/env bash
case "$*" in
  info|image*|volume*) exit 0 ;;
  *Config.Image*) echo old-image ;;
  *State.Running*nexent-management)
    case "$FAILURE" in
      legacy|missing) echo; exit 1 ;;
      stopped) echo false ;;
      *) echo true ;;
    esac ;;
  *State.Running*nexent-config)
    case "$FAILURE" in
      missing|selected-gone) echo true; exit 1 ;;
      *) echo true ;;
    esac ;;
  *Mounts*)
    case "$FAILURE" in
      wsl*) echo /run/desktop/mnt/host/wsl/docker-desktop-bind-mounts/Ubuntu/data ;;
      git-bash) echo "/run/desktop/mnt/host/c/old data/postgresql/data" ;;
      git-bash-wrong-mount) echo "/run/desktop/mnt/host/d/old data/postgresql/data" ;;
      wrong-mount) echo /wrong ;;
      *) echo "$ROOT_DIR/postgresql/data" ;;
    esac ;;
  *pg_basebackup*)
    [[ "$FAILURE" != git-bash || "$MSYS_NO_PATHCONV" == 1 ]] || exit 1
    tar -cf - -C "$PG" .
    [ "$FAILURE" != stream ] ;;
  *"du -sk"*)
    [[ "$FAILURE" != git-bash || "$MSYS_NO_PATHCONV" == 1 ]] || exit 1
    printf '8\t/data\n' ;;
  *) echo "Unexpected Docker invocation: $*" >&2; exit 1 ;;
esac
""")
    docker.chmod(0o755)
    archive = tmp_path / "archive"
    script = REPO / "deploy/docker/backup.sh"
    if failure.startswith("wsl"):
        # Mirror the WSL mount tree without requiring a privileged host bind.
        desktop = tmp_path / "wsl/docker-desktop-bind-mounts/Ubuntu"
        desktop.mkdir(parents=True)
        (desktop / "data").symlink_to(root / ("postgresql/data" if failure == "wsl" else "skills"),
                                      target_is_directory=True)
        local = tmp_path / "docker-scripts/backup.sh"
        local.parent.mkdir()
        (tmp_path / "common").symlink_to(REPO / "deploy/common", target_is_directory=True)
        local.write_text(script.read_text().replace('mount="/mnt/wsl/', f'mount="{tmp_path}/wsl/'))
        script = local
    if failure.startswith("git-bash"):
        converter = tmp_path / "cygpath"
        converter.write_text(r"""#!/usr/bin/env bash
case "$1 $2" in
  "-u /c/old data/postgresql/data") echo "$ROOT_DIR/postgresql/data" ;;
  "-u /d/old data/postgresql/data") echo "$ROOT_DIR/skills" ;;
  "-w $ROOT_DIR/"*) printf '%s\n' "C:\\old data\\${2#"$ROOT_DIR/"}" | tr '/' '\\' ;;
  *) exit 1 ;;
esac
""")
        converter.chmod(0o755)
    (archive / "config").mkdir(parents=True)
    manager = "nexent-config" if failure == "selected-gone" else ""
    result = subprocess.run(
        [BASH, str(script), "--backup-dir", str(archive)],
        env=dict(os.environ, PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}", PG=str(pg),
                 NEXENT_BACKUP_ENV_FILE=str(env), NEXENT_UPGRADE_DIR=str(archive),
                 FAILURE=failure, UPGRADE_MANAGEMENT_CONTAINER=manager),
        capture_output=True, text=True, timeout=15,
    )
    assert (root / "volumes/db/data/.sentinel").is_file()
    if failure in ("missing", "stopped", "selected-gone"):
        assert result.returncode != 0 and "nexent-" in result.stderr
        assert not list(archive.glob("docker-*"))
        return
    if failure not in ("", "legacy", "wsl", "git-bash"):
        assert result.returncode != 0
        assert not [p for p in archive.glob("docker-*") if p.suffix != ".partial"]
        assert ("mount" if failure.endswith("wrong-mount") else "PostgreSQL") in result.stderr
        return
    assert result.returncode == 0, result.stderr
    mapping = (archive / "config/backup-paths.tsv").read_text(encoding="utf-8").splitlines()
    if failure == "git-bash":
        assert mapping[0] == "old data/postgresql/data\t" + r"C:\old data\postgresql\data"
    else:
        assert mapping[0] == f"old data/postgresql/data\t{root / 'postgresql/data'}"
    backup, = archive.glob("docker-*")
    assert {p.name for p in backup.iterdir()} == {root.name}
    copied = backup / root.name
    assert {p.name for p in copied.iterdir()} == {"postgresql", "skills", "project-config", "nginx"}
    assert (copied / "postgresql/data/backup_label").is_file()
    assert not (copied / "postgresql/data/.sentinel").exists()
    assert (copied / "nginx/ssl/.sentinel").read_text() == "nginx/ssl"
    assert (copied / "skills/.sentinel").read_text() == "skills"


def test_upgrade_leaves_original_supabase_storage_untouched(tmp_path):
    data = tmp_path / "volumes/db/data"
    data.mkdir(parents=True)
    old = data / "PG_VERSION"
    old.write_text("15")
    old.chmod(0o600)
    result = run_shell(shell_function("docker", "prepare_directory_and_data") + r'''
set -e
ROOT_DIR="$ROOT"
SQL_DIR="$ROOT"
NEXENT_USER_DIR="$ROOT/user"
DOCKER_ASSETS_DIR="$ROOT/assets"
NEXENT_UPGRADE_DIR="$ROOT/backup"
mkdir -p "$DOCKER_ASSETS_DIR"/{volumes,scripts}
touch "$ROOT/init.sql" "$DOCKER_ASSETS_DIR/scripts/sample.py" "$DOCKER_ASSETS_DIR/volumes/new"
create_dir_with_permission() { mkdir -p "$1"; }
prepare_project_config_dir() { :; }
prepare_agent_workspace() { :; }
prepare_directory_and_data
''', dict(os.environ, ROOT=str(tmp_path)))
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "volumes/new").exists()
    assert old.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("owner,local", [("nexent", True), ("nexent", False), ("unrelated", True)])
def test_chart_retains_only_legacy_storage_owned_by_this_release(tmp_path, owner, local):
    helm = shutil.which("helm")
    if not helm:
        pytest.skip("Helm is required to render the retention template")
    (tmp_path / "templates").mkdir()
    (tmp_path / "Chart.yaml").write_text("apiVersion: v2\nname: retention\nversion: 1.0.0\n")
    template = (REPO / "deploy/k8s/helm/nexent/templates/legacy-storage.yaml").read_text()
    # Substitute only cluster lookups. Render the real ownership checks and resource bodies.
    template = template.replace('lookup "v1" "PersistentVolumeClaim" .Release.Namespace "nexent-supabase-db"',
                                ".Values.claim").replace('lookup "v1" "PersistentVolume" "" "nexent-supabase-db-pv"',
                                                        ".Values.volume")
    (tmp_path / "templates/legacy-storage.yaml").write_text(template)
    tags = {"meta.helm.sh/release-name": owner, "meta.helm.sh/release-namespace": "legacy"}
    claim = {"metadata": {"name": "nexent-supabase-db", "annotations": tags},
             "spec": {"volumeName": "nexent-supabase-db-pv" if local else "dynamic-pv"}}
    volume = {"metadata": {"name": "nexent-supabase-db-pv", "annotations": tags},
              "spec": {"persistentVolumeReclaimPolicy": "Retain"}}
    (tmp_path / "values.yaml").write_text(yaml.safe_dump(dict(claim=claim, volume=volume)))
    rendered = subprocess.check_output([helm, "template", "nexent", str(tmp_path), "-n", "legacy", "--is-upgrade"],
                                       text=True)
    docs = [d for d in yaml.safe_load_all(rendered) if d]
    if owner != "nexent":
        assert not docs
        return
    assert {d["kind"] for d in docs} == ({"PersistentVolumeClaim", "PersistentVolume"} if local
                                         else {"PersistentVolumeClaim"})
    for doc in docs:
        src = claim if doc["kind"] == "PersistentVolumeClaim" else volume
        assert doc["metadata"]["name"] == src["metadata"]["name"]
        assert doc["metadata"]["annotations"]["helm.sh/resource-policy"] == "keep"
        assert doc["spec"] == src["spec"]
