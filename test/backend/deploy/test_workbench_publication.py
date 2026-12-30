# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Deployment hook regression tests with isolated container/cluster commands."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
BASH = shutil.which("bash") if os.name != "nt" else "C:/Program Files/Git/bin/bash.exe"


def shell_function(platform, name):
    source = (REPO / f"deploy/{platform}/deploy.sh").read_text(encoding="utf-8")
    match = re.search(rf"^{name}\(\) \{{\n.*?^\}}", source, re.MULTILINE | re.DOTALL)
    assert match, f"Missing deployment function: {platform}/{name}"
    return match.group()


def run_shell(script, env=None):
    prelude = 'source "$1" || exit\nshift\n'
    common = (REPO / "deploy/common/common.sh").as_posix()
    return subprocess.run([BASH, "-c", prelude + script, "deploy-test", common], env=env,
                          capture_output=True, text=True, check=False, timeout=20)


@pytest.mark.parametrize("probe_status", [0, 2], ids=["accepting", "no-response"])
def test_docker_upgrade_probes_container_database(tmp_path, monkeypatch, probe_status):
    probe = tmp_path / "pg_isready"
    probe.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\nexit "$PROBE_STATUS"\n', encoding="utf-8", newline="\n")
    probe.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    monkeypatch.setenv("PROBE_STATUS", str(probe_status))
    result = run_shell(shell_function("docker", "docker_upgrade_ready") + r'''
export POSTGRES_USER=host_user POSTGRES_DB=host_db
docker() {
  if [ "$1" = inspect ]; then echo running; return; fi
  [ "$1" = exec ] && [ "$2" = nexent-postgresql ] || return 1
  shift 2
  POSTGRES_USER=app_user POSTGRES_DB="App DB" "$@"
}
docker_upgrade_ready nexent-postgresql
''')
    assert result.stdout.splitlines() == ["-q", "-U", "app_user", "-d", "App DB"]
    assert result.returncode == (1 if probe_status else 0), result.stderr


@pytest.mark.parametrize("failure", [False, True])
def test_docker_publication_uses_sql_entrypoint_and_stops_on_failure(failure):
    result = run_shell(shell_function("docker", "publish_shared_workbench") + r'''
DEPLOYMENT_SELECTED_DOCKER_SERVICES="nexent-management nexent-runtime"
docker_compose_command=container_command
ROOT_ENV_FILE="/deployment with spaces/.env"
COMPOSE_DIR="/deployment with spaces/compose"
COMPOSE_FILE_SUFFIX=".yml"
container_command() { printf '<%s>\n' "$@"; return ''' + str(17 if failure else 0) + r'''; }
publish_shared_workbench
''')
    assert result.returncode == (1 if failure else 0), result.stderr
    assert "<run>\n<--rm>\n<--no-deps>\n<--workdir>\n</opt/backend>" in result.stdout
    assert "<--env-file>\n</deployment with spaces/.env>" in result.stdout
    assert "<--env>\n<NEXENT_SQL_STARTUP_MODE=migrate>" in result.stdout
    assert "<--env>\n<NEXENT_SQL_SKIP_IF_CURRENT=true>" in result.stdout
    assert "<--entrypoint>\n</opt/nexent/scripts/start-backend.sh>\n<nexent-management>" in result.stdout
    assert "system.initialize && python -m management.services.agent.system.release" in result.stdout


@pytest.mark.parametrize("state,failed,removed", [
    ("absent", False, False),
    ("exited:0", False, True),
    ("exited:9", False, False),
    ("running:0", True, False),
    ("created:0", True, False),
    ("list-error", True, False),
    ("inspect-error", True, False),
    ("remove-error", True, True),
])
def test_legacy_sql_migration_cleanup(state, failed, removed):
    result = run_shell(shell_function("docker", "cleanup_legacy_sql_migrations") + r'''
docker() {
  case "$1" in
    ps)
      [[ "$*" == *"--filter label=com.docker.compose.project=nexent "* ]] || return 2
      [[ " $* " == *" --filter label=com.docker.compose.service=nexent-sql-migrate "* ]] || return 2
      [ "$STATE" != list-error ] || return 3
      [ "$STATE" = absent ] || echo old-id
      ;;
    inspect)
      [ "$STATE" != inspect-error ] || return 4
      if [ "$STATE" = remove-error ]; then echo exited:0; else echo "$STATE"; fi
      ;;
    rm) echo "REMOVE $*"; [ "$STATE" != remove-error ] ;;
    *) echo "UNEXPECTED $*" >&2; return 5 ;;
  esac
}
cleanup_legacy_sql_migrations
''', env={**os.environ, "STATE": state})
    output = result.stdout + result.stderr
    assert bool(result.returncode) == failed, output
    assert "UNEXPECTED" not in output
    assert [line for line in output.splitlines() if line.startswith("REMOVE ")] == (
        ["REMOVE rm old-id"] if removed else []
    )
    if state == "exited:9":
        assert "docker logs old-id" in output


@pytest.mark.parametrize("services", ["nexent-web", "nexent-runtime nexent-mcp", ""])
def test_docker_non_config_selection_does_not_publish(services):
    result = run_shell(shell_function("docker", "publish_shared_workbench") + f'''
DEPLOYMENT_SELECTED_DOCKER_SERVICES="{services}"
docker_compose_command=container_command
container_command() {{ echo UNEXPECTED; return 9; }}
publish_shared_workbench
''')
    assert result.returncode == 0, result.stderr
    assert "UNEXPECTED" not in result.stdout


@pytest.mark.parametrize("failure", [False, True])
def test_docker_core_start_waits_for_publication(failure):
    result = run_shell(shell_function("docker", "deploy_core_services") + r'''
DEPLOYMENT_SELECTED_DOCKER_SERVICES="nexent-management nexent-runtime"
docker_compose_command=container_command
ROOT_ENV_FILE=/deployment/.env
COMPOSE_DIR=/deployment/compose
COMPOSE_FILE_SUFFIX=.yml
prepare_core_service_deployment() { return 0; }
stop_legacy_workbench_writers() { return 0; }
retire_data_process_service() { return 0; }
retire_renamed_management_service() { echo RETIRE; }
publish_shared_workbench() { echo PUBLISH; return ''' + str(1 if failure else 0) + r'''; }
container_command() { echo START_CORE; }
deploy_core_services
''')
    assert result.returncode == (1 if failure else 0), result.stderr
    assert "PUBLISH" in result.stdout
    if failure:
        assert "START_CORE" not in result.stdout
        assert "RETIRE" not in result.stdout
    else:
        assert result.stdout.index("PUBLISH") < result.stdout.index("RETIRE") < result.stdout.index("START_CORE")


@pytest.mark.parametrize("pod,lookup_status,exec_status", [
    ("config-new", 0, 0), ("config-new", 0, 19), ("", 0, 0), ("", 1, 0),
])
def test_k8s_publication_uses_ready_config_environment(pod, lookup_status, exec_status):
    result = run_shell(shell_function("k8s", "publish_shared_workbench") + f'''
NAMESPACE="test-namespace"
find_ready_config_pod() {{ printf '%s' '{pod}'; return {lookup_status}; }}
kubectl() {{ printf '<%s>\\n' "$@"; return {exec_status}; }}
publish_shared_workbench
''')
    assert result.returncode == (1 if not pod or lookup_status or exec_status else 0), result.stderr
    if not pod or lookup_status:
        assert "<exec>" not in result.stdout
    else:
        assert "<exec>\n<-n>\n<test-namespace>\n<config-new>\n<-c>\n<nexent-management>" in result.stdout
        assert "cd /opt/backend && python -m management.services.agent.system.initialize" in result.stdout
        assert "system.initialize && python -m management.services.agent.system.release" in result.stdout


def test_k8s_application_hook_runs_after_skills_and_before_success():
    source = (REPO / "deploy/k8s/deploy.sh").read_text(encoding="utf-8")
    application = source[source.index("    # Step 8:"):source.index("    # Step 9:")]
    assert "if ! deploy_application_release;" in application
    flow = shell_function("k8s", "deploy_application_release")
    stages = ["validate_application_release", "start_runtime_deploy_lock", "require_previous_deployment_jobs_stopped",
              "stop_old_business_workloads", "helm_upgrade_application_release true", "run_system_agent_bootstrap",
              "require_runtime_deploy_lock",
              "helm_upgrade_application_release false", "wait_for_nexent_ready"]
    position = 0
    for stage in stages:
        position = flow.index(stage, position) + len(stage)
    bootstrap = shell_function("k8s", "run_system_agent_bootstrap")
    assert bootstrap.index("sync_official_skills_to_workspace") < bootstrap.index("nexent-bootstrap-start")
    assert 'deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "application"' in flow


@pytest.mark.parametrize("platform", ["docker", "k8s"])
@pytest.mark.parametrize("initialize_fails", [False, True])
def test_release_command_only_runs_after_successful_initialization(platform, initialize_fails):
    result = run_shell(shell_function(platform, "publish_shared_workbench") + r'''
DEPLOYMENT_SELECTED_DOCKER_SERVICES=nexent-management
docker_compose_command=execute_hook
ROOT_ENV_FILE=/deployment/.env
COMPOSE_DIR=/deployment/compose
COMPOSE_FILE_SUFFIX=.yml
NAMESPACE=test-namespace
find_ready_config_pod() { echo config-new; }
execute_hook() {
    local command="${!#}"
    (
        cd() { return 0; }
        python() {
            echo "PYTHON $*"
            if [[ "$*" == *system.initialize ]]; then
                return ''' + str(21 if initialize_fails else 0) + r'''
            fi
            return 0
        }
        eval "$command"
    )
}
kubectl() { execute_hook "$@"; }
publish_shared_workbench
''')
    assert result.returncode == (1 if initialize_fails else 0), result.stderr
    assert "PYTHON -m management.services.agent.system.initialize" in result.stdout
    release = "PYTHON -m management.services.agent.system.release"
    if initialize_fails:
        assert release not in result.stdout
    else:
        assert result.stdout.index("system.initialize") < result.stdout.index(release)


@pytest.mark.skipif(os.name != "nt", reason="Native MSYS argument conversion requires Windows Git Bash")
@pytest.mark.parametrize("compose_suffix", ["", " compose"])
@pytest.mark.parametrize("existing_exclusion", ["", "/existing/"])
@pytest.mark.parametrize("hook", ["publish_shared_workbench", "prepare_core_service_deployment"])
def test_git_bash_preserves_container_paths_and_converts_host_paths(tmp_path, compose_suffix, existing_exclusion, hook):
    env = os.environ.copy()
    env.pop("MSYS_NO_PATHCONV", None)
    env["MSYS2_ARG_CONV_EXCL"] = existing_exclusion
    env["NATIVE_PROBE"] = sys.executable
    env["HOST_DIRECTORY"] = str(tmp_path / "deployment with spaces")
    result = run_shell(shell_function("docker", hook) + r'''
DEPLOYMENT_SELECTED_DOCKER_SERVICES=nexent-management
NEXENT_IMAGE=backend:test
NEXENT_MANAGEMENT_IMAGE=management:test
docker() { return 0; }
ROOT_ENV_FILE="$(cygpath -u "$HOST_DIRECTORY")/.env"
COMPOSE_DIR="$(cygpath -u "$HOST_DIRECTORY")/compose"
COMPOSE_FILE_SUFFIX=.yml
container_command() {
    printf 'DURING_EXCLUDE=%s\n' "$MSYS2_ARG_CONV_EXCL"
    "$NATIVE_PROBE" -c 'import json, sys; print(json.dumps({"args": sys.argv[1:]}))' "$@"
}
docker_compose_command="container_command''' + compose_suffix + r'''"
''' + hook + r''' nexent-management
printf 'AFTER_EXCLUDE=%s\n' "$MSYS2_ARG_CONV_EXCL"
''', env=env)
    assert result.returncode == 0, result.stderr
    args, = [json.loads(line)["args"] for line in result.stdout.splitlines() if line.startswith("{")]
    expected_exclusion = existing_exclusion
    if hook == "publish_shared_workbench":
        assert args[args.index("--workdir") + 1] == "/opt/backend"
        assert args[args.index("--entrypoint") + 1] == "/opt/nexent/scripts/start-backend.sh"
        expected_exclusion = (existing_exclusion + ";" if existing_exclusion else "") + "/opt/"
    else:
        assert args[-2:] == ["config", "--quiet"]
    assert Path(args[args.index("--env-file") + 1]) == Path(env["HOST_DIRECTORY"]) / ".env"
    assert Path(args[args.index("-f") + 1]) == Path(env["HOST_DIRECTORY"]) / "compose/docker-compose.yml"
    assert f"DURING_EXCLUDE={expected_exclusion}\n" in result.stdout
    assert f"AFTER_EXCLUDE={existing_exclusion}\n" in result.stdout


@pytest.mark.parametrize("failed_stage", ["", "prepare", "stop", "cleanup", "publish"])
def test_docker_upgrade_stops_old_writers_before_migrating(failed_stage):
    result = run_shell(shell_function("docker", "deploy_core_services") + r'''
DEPLOYMENT_SELECTED_DOCKER_SERVICES="nexent-management nexent-runtime"
docker_compose_command=container_command
ROOT_ENV_FILE=/deployment/.env
COMPOSE_DIR=/deployment/compose
COMPOSE_FILE_SUFFIX=.yml
failed_stage="''' + failed_stage + r'''"
prepare_core_service_deployment() { echo EVENT:PREPARE; [ "$failed_stage" != prepare ]; }
stop_legacy_workbench_writers() { echo EVENT:GUARD; [ "$failed_stage" != stop ]; }
retire_data_process_service() { echo EVENT:CLEANUP; [ "$failed_stage" != cleanup ]; }
publish_shared_workbench() { echo EVENT:PUBLISH; [ "$failed_stage" != publish ]; }
retire_renamed_management_service() { echo EVENT:RETIRE; }
container_command() { echo EVENT:START; }
deploy_core_services
''')
    events = [line for line in result.stdout.splitlines() if line.startswith("EVENT:")]
    expected = ["EVENT:PREPARE", "EVENT:GUARD", "EVENT:CLEANUP", "EVENT:PUBLISH", "EVENT:RETIRE", "EVENT:START"]
    if failed_stage:
        expected = expected[:{"prepare": 1, "stop": 2, "cleanup": 3, "publish": 4}[failed_stage]]
    assert events == expected
    assert result.returncode == (1 if failed_stage else 0), result.stderr


@pytest.mark.parametrize("running,state,failure,queries,stopped", [
    ("none", "pending", "", False, False),
    ("shared", "pending", "", False, False),
    ("mixed", "complete", "", True, False),
    ("mixed", "pending", "", True, True),
    ("mixed", "pending", "list", False, False),
    ("mixed", "pending", "inspect", False, False),
    ("mixed", "pending", "query", True, False),
    ("mixed", "invalid", "", True, False),
    ("mixed", "pending", "stop", True, True),
])
def test_workbench_guard_stops_only_legacy_config_when_migration_is_pending(running, state, failure, queries, stopped):
    env = {**os.environ, "TEST_SCRIPT_DIR": (REPO / "deploy/docker").as_posix(),
           "TEST_RUNNING": running, "TEST_STATE": state, "TEST_FAILURE": failure}
    result = run_shell(shell_function("docker", "stop_legacy_workbench_writers") + r'''
SCRIPT_DIR="$TEST_SCRIPT_DIR"
ROOT_ENV_FILE=/deployment/.env
COMPOSE_DIR=/deployment/compose
COMPOSE_FILE_SUFFIX=.yml
docker_compose_command=container_command
container_command() {
    printf 'PROBE:%s\n' "$*" >&2
    cat >&2
    [ "$TEST_FAILURE" != query ] || return 16
    printf '%s\n' "$TEST_STATE"
}
docker() {
    case "$1" in
      ps)
        printf 'LIST:%s\n' "$*" >&2
        [ "$TEST_FAILURE" != list ] || return 12
        case "$TEST_RUNNING" in
          shared) echo shared-config ;;
          mixed) printf 'legacy-a\nshared-config\nlegacy-b\n' ;;
        esac
        ;;
      exec)
        [ "$TEST_FAILURE" != inspect ] || return 13
        if [ "$2" = shared-config ]; then echo shared; else echo legacy; fi
        ;;
      stop)
        printf 'STOP:%s\n' "$*"
        [ "$TEST_FAILURE" != stop ] || return 14
        ;;
      *) return 15 ;;
    esac
}
stop_legacy_workbench_writers
''', env=env)
    assert result.returncode == (1 if failure or state == "invalid" else 0), result.stderr
    assert "LIST:ps -q --filter label=com.docker.compose.project=nexent --filter name=^/nexent-(management|config)$" in result.stderr
    assert ("PROBE:" in result.stderr) is queries
    if queries:
        assert "run --rm --no-deps -T --entrypoint sh nexent-management" in result.stderr
        assert "__once_shared_system_agents_v1" in result.stderr
    assert [line for line in result.stdout.splitlines() if line.startswith("STOP:")] == (
        ["STOP:stop -t 60 legacy-a legacy-b"] if stopped else []
    )


@pytest.mark.parametrize("stage", ["success", "absent", "ps", "stop", "rm"])
def test_data_process_retirement_is_project_scoped_and_fails_closed(stage):
    result = run_shell(shell_function("docker", "retire_data_process_service") + r'''
stage="''' + stage + r'''"
docker() {
  echo "$*" >&2
  [ "$stage" != "$1" ] || return 1
  if [ "$1" = ps ] && [ "$stage" != absent ]; then printf 'abc\ndef\n'; fi
}
retire_data_process_service
''')
    commands = [
        "ps -aq --filter label=com.docker.compose.project=nexent --filter label=com.docker.compose.service=nexent-data-process",
        "stop -t 30 abc", "rm abc", "stop -t 30 def", "rm def",
    ]
    assert result.stderr.splitlines() == commands[:{"absent": 1, "ps": 1, "stop": 2, "rm": 3, "success": 5}[stage]]
    assert result.returncode == (0 if stage in ("success", "absent") else 1)


def test_service_rename_removes_only_old_project_containers_without_volumes():
    result = run_shell(shell_function("docker", "retire_renamed_management_service") + r'''
docker() {
  echo "DOCKER:$*" >&2
  case "$1" in
    ps) printf 'nexent-management\nnexent-nexent-config-run-helper\n' ;;
    stop|rm) ;;
    *) return 1 ;;
  esac
}
retire_renamed_management_service
''')
    assert result.returncode == 0, result.stderr
    assert result.stderr.splitlines() == [
        "DOCKER:ps -a --format {{.Names}} --filter label=com.docker.compose.project=nexent "
        "--filter label=com.docker.compose.service=nexent-config",
        "DOCKER:stop -t 30 nexent-management",
        "DOCKER:rm nexent-management",
    ]


@pytest.mark.parametrize("old_url,expected", [
    ("http://nexent-config:5010/", "http://nexent-management:5010"),
    ("https://management.example.test", "https://management.example.test"),
])
def test_prepare_migrates_only_the_old_management_default(old_url, expected):
    result = run_shell(shell_function("docker", "prepare_core_service_deployment") + r'''
ROOT_ENV_FILE=/deployment/.env
docker_compose_command=container_command
MANAGEMENT_AGENTOS_URL="''' + old_url + r'''"
deployment_update_env_var_file() { printf 'WRITE:%s\n' "$*"; }
container_command() { printf 'COMPOSE:%s\n' "$MANAGEMENT_AGENTOS_URL"; }
prepare_core_service_deployment
''')
    assert result.returncode == 0, result.stderr
    assert f"COMPOSE:{expected}" in result.stdout
    assert ("WRITE:" in result.stdout) == (old_url != expected)


@pytest.mark.parametrize("failed_stage", ["", "config", "pull", "local_missing"])
def test_preflight_prepares_images_without_starting_containers(failed_stage):
    result = run_shell(shell_function("docker", "prepare_core_service_deployment") + r'''
docker_compose_command=container_command
ROOT_ENV_FILE=/deployment/.env
COMPOSE_DIR=/deployment/compose
COMPOSE_FILE_SUFFIX=.yml
NEXENT_IMAGE=backend:test
NEXENT_MANAGEMENT_IMAGE=management:test
NEXENT_RUNTIME_IMAGE=runtime:test
NEXENT_WEB_IMAGE=web:test
failed_stage="''' + failed_stage + r'''"
DEPLOYMENT_IMAGE_SOURCE=general
[ "$failed_stage" != local_missing ] || DEPLOYMENT_IMAGE_SOURCE=local-latest
container_command() {
  printf 'COMPOSE:%s\n' "$*"
  [[ "$*" == *'config --quiet' ]] && [ "$failed_stage" != config ]
}
docker() {
  if [ "$1 $2" = 'image inspect' ]; then
    [ "$failed_stage" != pull ] && [ "$failed_stage" != local_missing ]
  elif [ "$1" = pull ]; then
    echo "PULL:$2"
    return 15
  else
    echo UNEXPECTED_COMMAND
    return 16
  fi
}
prepare_core_service_deployment nexent-management nexent-runtime nexent-web
''')
    assert result.returncode == (1 if failed_stage else 0), result.stderr
    compose, = [line for line in result.stdout.splitlines() if line.startswith("COMPOSE:")]
    assert compose.endswith("config --quiet")
    assert "UNEXPECTED_COMMAND" not in result.stdout
    if failed_stage == "pull":
        assert "PULL:management:test" in result.stdout
    else:
        assert "PULL:" not in result.stdout


def test_preflight_pulls_each_missing_image_once_without_starting_containers():
    result = run_shell(shell_function("docker", "prepare_core_service_deployment") + r'''
docker_compose_command=container_command
ROOT_ENV_FILE=/deployment/.env
COMPOSE_DIR=/deployment/compose
COMPOSE_FILE_SUFFIX=.yml
NEXENT_IMAGE=backend:test
NEXENT_MANAGEMENT_IMAGE=management:test
NEXENT_RUNTIME_IMAGE=runtime:test
NEXENT_OPS_IMAGE=ops:test
docker() {
  if [ "$1" = image ]; then return 1; fi
  printf 'PULL:%s\n' "$2"
}
container_command() { printf 'COMPOSE:%s\n' "$*"; }
prepare_core_service_deployment nexent-management nexent-runtime nexent-mcp nexent-ops
''')
    assert result.returncode == 0, result.stderr
    assert [line for line in result.stdout.splitlines() if line.startswith("PULL:")] == [
        "PULL:management:test", "PULL:runtime:test", "PULL:ops:test",
    ]
    assert result.stdout.index("config --quiet") < result.stdout.index("PULL:management:test")
    assert "run --rm" not in result.stdout


def test_web_only_deployment_does_not_stop_or_run_workbench_migration():
    result = run_shell(shell_function("docker", "deploy_core_services") + r'''
DEPLOYMENT_SELECTED_DOCKER_SERVICES=nexent-web
verify_web_activation() { echo WEB_ACTIVE; }
docker_compose_command=container_command
ROOT_ENV_FILE=/deployment/.env
COMPOSE_DIR=/deployment/compose
COMPOSE_FILE_SUFFIX=.yml
prepare_core_service_deployment() { echo PREPARE; }
stop_legacy_workbench_writers() { echo UNEXPECTED_GUARD; return 1; }
publish_shared_workbench() { case " $DEPLOYMENT_SELECTED_DOCKER_SERVICES " in *" nexent-management "*) echo MIGRATE ;; esac; }
container_command() { echo START; }
deploy_core_services
''')
    assert result.returncode == 0, result.stderr
    assert "UNEXPECTED_GUARD" not in result.stdout
    assert "MIGRATE" not in result.stdout
    assert "START" in result.stdout
