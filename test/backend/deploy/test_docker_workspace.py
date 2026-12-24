# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit coverage for Docker data root and agent workspace initialization."""

import os
import re
import shutil
import stat
import subprocess

import pytest

from .test_workbench_publication import BASH, REPO, run_shell, shell_function


@pytest.mark.parametrize(
    "components,mode,directory,tls_status,hash_status,expected_calls,expected_result",
    [
        ("infrastructure", "disabled", "conflict", 0, 0, [], ("", "", "")),
        ("infrastructure,application", "disabled", "missing", 0, 0, ["tls"], ("disabled", "false", "")),
        ("application", "custom", "existing", 0, 0, ["tls", "hash:fixture.pem"], ("custom", "true", "fixture-hash")),
        ("application", "disabled", "conflict", 0, 0, [], None),
        ("application", "disabled", "missing", 7, 0, ["tls"], None),
        ("application", "custom", "existing", 0, 9, ["tls", "hash:fixture.pem"], None),
    ],
    ids=["without-web", "create-http", "preserve-https", "route-directory-conflict", "tls-fails", "hash-fails"],
)
def test_docker_prepares_custom_web_routes_before_tls(
    tmp_path, monkeypatch, components, mode, directory, tls_status, hash_status, expected_calls, expected_result,
):
    root = tmp_path / "nexent data"
    routes = root / "nginx/routes.d"
    fragment = routes / "reports.conf"
    config = "location /reports/ { proxy_pass http://reports:8080/; }\n"
    if directory == "existing":
        routes.mkdir(parents=True)
        fragment.write_text(config, encoding="utf-8")
    elif directory == "conflict":
        routes.parent.mkdir(parents=True)
        routes.write_text("keep existing file", encoding="utf-8")

    calls = tmp_path / "prepare-calls"
    monkeypatch.setenv("ROOT_DIR", root.as_posix())
    monkeypatch.setenv("WEB_TEST_COMPONENTS", components)
    monkeypatch.setenv("DEPLOYMENT_HTTPS_MODE", mode)
    monkeypatch.setenv("WEB_TEST_CALLS", calls.as_posix())
    monkeypatch.setenv("WEB_TEST_TLS_STATUS", str(tls_status))
    monkeypatch.setenv("WEB_TEST_HASH_STATUS", str(hash_status))

    main = shell_function("docker", "main_deploy")
    routes_setup = main.index('mkdir -p "$ROOT_DIR/nginx/routes.d"')
    start = main.rindex('  if deployment_csv_contains "$DEPLOYMENT_COMPONENTS" application; then', 0, routes_setup)
    end = main.index("\n  fi\n", routes_setup) + len("\n  fi\n")
    result = run_shell(r'''
DEPLOYMENT_COMPONENTS="$WEB_TEST_COMPONENTS"
unset NEXENT_HTTPS_MODE NEXENT_AUTH_COOKIE_SECURE NEXENT_WEB_TLS_CERT_SHA256
# Some mkdir implementations omit the conflicting path from their diagnostic.
mkdir() {
  command mkdir "$@" 2>/dev/null || {
    printf '%s\n' 'mkdir: Already exists' >&2
    return 1
  }
}
deployment_https_prepare() {
  printf '%s\n' tls >> "$WEB_TEST_CALLS"
  [ -d "$ROOT_DIR/nginx/routes.d" ] || return 1
  DEPLOYMENT_HTTPS_CERT_PATH=fixture.pem
  return "$WEB_TEST_TLS_STATUS"
}
deployment_sha256_file() {
  printf 'hash:%s\n' "$1" >> "$WEB_TEST_CALLS"
  printf '%s\n' fixture-hash
  return "$WEB_TEST_HASH_STATUS"
}
''' + main[start:end] + r'''
printf '%s\n' "${NEXENT_HTTPS_MODE:-}|${NEXENT_AUTH_COOKIE_SECURE:-}|${NEXENT_WEB_TLS_CERT_SHA256:-}"
''')

    assert (calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []) == expected_calls
    if expected_result is None:
        assert result.returncode == 1
        assert not result.stdout
    else:
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "|".join(expected_result)

    if directory == "conflict":
        assert routes.read_text(encoding="utf-8") == "keep existing file"
        if expected_result is None:
            assert "mkdir" in result.stderr.lower() and "exists" in result.stderr.lower()
            assert routes.as_posix() in result.stderr
    else:
        assert routes.is_dir()
    if directory == "existing":
        assert fragment.read_text(encoding="utf-8") == config


@pytest.fixture
def root_dir_config(tmp_path, monkeypatch):
    caller = tmp_path / "caller"
    compose = tmp_path / "deploy/docker/compose"
    caller.mkdir()
    compose.mkdir(parents=True)
    env_file = tmp_path / ".env"
    monkeypatch.setenv("DOCKER_DEPLOY_CALLER_DIR", caller.resolve().as_posix())
    monkeypatch.setenv("COMPOSE_DIR", compose.resolve().as_posix())
    monkeypatch.setenv("ROOT_ENV_FILE", env_file.as_posix())
    monkeypatch.delenv("ROOT_DIR", raising=False)
    monkeypatch.delenv("NEXENT_DEPLOY_LOG_FILE", raising=False)

    def configure(argument, saved):
        env_file.write_text(f'KEEP_SETTING=true\nROOT_DIR="{saved}"\n', encoding="utf-8")
        monkeypatch.setenv("ROOT_DIR_PARAM", argument)
        functions = ("is_windows_env", "resolve_docker_root_dir", "configure_root_dir_from_env", "update_env_var")
        definitions = "\n".join(shell_function("docker", name) for name in functions)
        return run_shell(definitions + r'''
cd -- "${COMPOSE_DIR%/*}" || exit
persist_log_dir() { :; }
prepare_log_dir_on_host() { printf 'Prepared root: %s\n' "$ROOT_DIR"; }
configure_root_dir_from_env || exit "$?"
bash -c 'printf "Exported root: %s\n" "$ROOT_DIR"'
''')

    return env_file, configure


@pytest.mark.parametrize("argument,saved,destination,existing", [
    ("./root data", "unused", "caller/root data", False),
    ("", "./root data", "deploy/docker/compose/root data", True),
    ("{tmp}/absolute data", "unused", "absolute data", False),
    ("", "{tmp}/absolute data", "absolute data", True),
], ids=["relative-flag", "relative-env", "absolute-flag", "absolute-env"])
def test_configure_root_dir_exports_and_persists_absolute_path(
    tmp_path, root_dir_config, argument, saved, destination, existing
):
    env_file, configure = root_dir_config
    root = tmp_path / destination
    data = root / "existing-data"
    if existing:
        root.mkdir()
        data.write_text("keep data", encoding="utf-8")

    base = tmp_path.resolve().as_posix()
    result = configure(argument.format(tmp=base), saved.format(tmp=base))

    assert result.returncode == 0, result.stderr
    assert root.is_dir()
    expected = root.resolve().as_posix()
    assert f"Prepared root: {expected}\n" in result.stdout
    assert f"Exported root: {expected}\n" in result.stdout
    assert env_file.read_text(encoding="utf-8") == f'KEEP_SETTING=true\nROOT_DIR="{expected}"\n'
    assert not (tmp_path / "deploy/docker/root data").exists()
    if existing:
        assert data.read_text(encoding="utf-8") == "keep data"


def test_configure_root_dir_file_conflict_preserves_saved_value(tmp_path, root_dir_config):
    env_file, configure = root_dir_config
    conflict = tmp_path / "caller/root data"
    conflict.write_text("keep file", encoding="utf-8")

    result = configure("./root data", "./saved root")

    assert result.returncode != 0
    assert "root data" in result.stdout + result.stderr
    assert "Prepared root:" not in result.stdout
    assert conflict.read_text(encoding="utf-8") == "keep file"
    assert env_file.read_text(encoding="utf-8") == 'KEEP_SETTING=true\nROOT_DIR="./saved root"\n'


@pytest.mark.parametrize("state", ["fresh", "existing", "ready", "conflict", "chmod-error"])
def test_prepare_agent_workspace(tmp_path, state):
    if os.name != "posix" and state in {"ready", "chmod-error"}:
        pytest.skip("This case requires POSIX workspace permissions")
    root = tmp_path / "nexent data"
    root.mkdir()
    workspace = root / "agent-workspace"
    data = workspace / "input"
    has_existing_data = state in {"existing", "ready", "chmod-error"}
    if has_existing_data:
        workspace.mkdir()
        data.write_text("keep-workspace-data", encoding="utf-8")
        if os.name == "posix":
            workspace.chmod(0o711 if state == "ready" else 0o700)
            data.chmod(0o600)
    elif state == "conflict":
        workspace.write_text("existing-file", encoding="utf-8")
    original_root_mode = stat.S_IMODE(root.stat().st_mode)

    functions = ("prepare_agent_workspace", "refresh_official_skills", "prepare_directory_and_data")
    definitions = "\n".join(shell_function("docker", name) for name in functions)
    script = definitions + r'''
ROOT_DIR="$1"
WORKSPACE_TEST_STATE="$2"
SQL_DIR="$ROOT_DIR/sql"
DOCKER_ASSETS_DIR="$ROOT_DIR/assets"
create_dir_with_permission() { :; }
prepare_project_config_dir() { echo "PROJECT_CONFIG_STARTED"; }
chmod() {
  if [ "${!#}" = "$ROOT_DIR/agent-workspace" ]; then
    echo "WORKSPACE_CHMOD"
    [ "$WORKSPACE_TEST_STATE" != "chmod-error" ] || return 1
    command chmod "$@"
  fi
}
cp() { :; }
umask 077
prepare_directory_and_data
'''
    result = subprocess.run(
        [BASH, "-c", script, "workspace-test", root.as_posix(), state],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=20,
    )

    if state in {"conflict", "chmod-error"}:
        assert result.returncode == 1, result.stdout + result.stderr
        assert "PROJECT_CONFIG_STARTED" not in result.stdout
    else:
        assert result.returncode == 0, result.stderr
        assert workspace.is_dir()

    if state == "conflict":
        assert workspace.read_text(encoding="utf-8") == "existing-file"
        return
    if has_existing_data:
        assert data.read_text(encoding="utf-8") == "keep-workspace-data"
    if os.name == "posix":
        assert stat.S_IMODE(root.stat().st_mode) == original_root_mode
        assert stat.S_IMODE(workspace.stat().st_mode) == (0o700 if state == "chmod-error" else 0o711)
        assert ("WORKSPACE_CHMOD" in result.stdout) == (state != "ready")
        if has_existing_data:
            assert stat.S_IMODE(data.stat().st_mode) == 0o600


def test_official_resources_use_only_data_root(tmp_path):
    root = tmp_path / "custom data"
    assets = tmp_path / "assets"
    for folder in ("scripts", "volumes", "official-skills-zip"):
        (assets / folder).mkdir(parents=True)
    (assets / "scripts/example.py").touch()
    (assets / "init.sql").touch()
    archive = assets / "official-skills-zip/bundled.zip"
    archive.write_bytes(b"v1")
    env = dict(os.environ, ROOT_DIR=str(root), HOME=str(tmp_path), SQL_DIR=str(assets),
               DOCKER_ASSETS_DIR=str(assets), NEXENT_USER_DIR=str(tmp_path / "unused"), NEXENT_UPGRADE_DIR="")
    functions = ("create_dir_with_permission", "prepare_agent_workspace", "refresh_official_skills",
                 "prepare_directory_and_data")
    script = "\n".join(shell_function("docker", name) for name in functions) + r'''
prepare_project_config_dir() { :; }
prepare_directory_and_data
'''
    result = run_shell(script, env)
    assert result.returncode == 0, result.stderr
    assert (root / "official-skills-zip/bundled.zip").read_bytes() == b"v1"
    protected = [root / name / "PG_VERSION" for name in ("postgresql/data", "volumes/db/data")]
    for path in protected:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("15")
        if os.name == "posix":
            path.parent.chmod(0o700)
            path.chmod(0o600)
    profile = root / "official-agents/custom"
    profile.write_text("preserve")
    archive.write_bytes(b"v2")
    result = run_shell(script, env)
    assert result.returncode == 0, result.stderr
    assert (root / "official-skills-zip/bundled.zip").read_bytes() == b"v2"
    assert profile.read_text() == "preserve"
    for path in protected:
        assert path.read_text() == "15"
        if os.name == "posix":
            assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not (tmp_path / "unused").exists()
    assert not (tmp_path / "nexent").exists()


def test_uninstall_only_cleans_managed_data_subdirectories(tmp_path):
    root = tmp_path / "custom data"
    legacy = tmp_path / "nexent"
    legacy.mkdir()
    (legacy / "README.md").write_text("checkout")
    managed = {"official-skills-zip", "official-agents", "agent-workspace"}
    for compose in (REPO / "deploy/docker/compose").glob("docker-compose*.yml"):
        managed.update(re.findall(r"^\s*-\s+\$\{ROOT_DIR[^}]*\}/([\w.-]+)", compose.read_text(encoding="utf-8"), re.M))
    for folder in managed | {"unrelated"}:
        (root / folder).mkdir(parents=True)
    (root / ".nexent-upgrade.lock").touch()
    source = (REPO / "deploy/docker/uninstall.sh").read_text(encoding="utf-8")
    cleanup = re.search(r"^remove_nexent_data_dirs\(\) \{.*?^\}", source, re.MULTILINE | re.DOTALL)
    result = run_shell(cleanup.group() + "\nremove_nexent_data_dirs",
                       dict(os.environ, ROOT_DIR=str(root), HOME=str(tmp_path), DEPLOYMENT_LANGUAGE="en"))
    assert result.returncode == 0, result.stderr
    assert list(root.iterdir()) == [root / "unrelated"]
    assert (legacy / "README.md").read_text() == "checkout"


@pytest.mark.parametrize("broken_archive", [False, True])
def test_official_agents_stream_profiles_to_workspace_pvc(tmp_path, broken_archive):
    deploy = tmp_path / "deploy"
    profile = deploy / "official-agents/example"
    profile.mkdir(parents=True)
    (profile / "agent.json").write_text("{}")
    (profile / ".metadata").write_text("copied")
    script = shutil.copy2(REPO / "deploy/deploy-official-agents.sh", deploy)
    pvc = tmp_path / "fake pvc"
    previous = pvc / "official-agents/example"
    previous.mkdir(parents=True)
    (previous / "old").touch()
    kubectl = tmp_path / "kubectl"
    kubectl.write_text(r'''#!/bin/bash
set -eu
case "$*" in
  "exec -i -n demo deployment/nexent-config -- sh -ec "*)
    shift 6
    [ "${@: -2:1}" = /mnt/nexent/official-agents ]
    if [ "$BROKEN" = True ]; then exec sh -ec "$3" _ "$PVC/official-agents" "$6" </dev/null; fi
    exec sh -ec "$3" _ "$PVC/official-agents" "$6" ;;
  "exec deployment/nexent-config -n demo -- curl "*)
    test -f "$PVC/official-agents/example/agent.json"
    echo '{"synchronized":1}' > "$PVC/synced"
    cat "$PVC/synced" ;;
  *) exit 2 ;;
esac
''')
    kubectl.chmod(0o755)
    env = dict(os.environ, HOME=str(tmp_path), PVC=str(pvc), BROKEN=str(broken_archive),
               PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    result = subprocess.run([BASH, script, "--kubernetes", "--namespace", "demo"], env=env,
                            input="all\n", text=True, capture_output=True, timeout=15)
    assert (result.returncode != 0) == broken_archive, result.stdout + result.stderr
    assert not (tmp_path / "nexent").exists()
    assert not list(pvc.glob(".official-agents.*"))
    assert (previous / "old").exists() == broken_archive
    assert (pvc / "synced").exists() != broken_archive
    if not broken_archive:
        assert (previous / ".metadata").read_text() == "copied"
