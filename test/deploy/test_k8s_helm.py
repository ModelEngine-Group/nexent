# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import base64
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml


PROJECT_ROOT = Path(__file__).resolve().parents[2]
HELM_ROOT = PROJECT_ROOT / "deploy" / "k8s" / "helm"
APPLICATION_CHART_SOURCE = HELM_ROOT / "nexent"
INFRASTRUCTURE_CHART_SOURCE = HELM_ROOT / "nexent-infrastructure"
WEB_DOCKERFILE = PROJECT_ROOT / "deploy" / "images" / "dockerfiles" / "web" / "Dockerfile"
OFFICIAL_SKILLS_DIR = PROJECT_ROOT / "deploy" / "docker" / "assets" / "official-skills-zip"

APPLICATION_DEPLOYMENTS = {
    "nexent-config",
    "nexent-mcp",
    "nexent-gateway",
    "nexent-ops",
    "nexent-runtime",
    "nexent-web",
}
INFRASTRUCTURE_DEPLOYMENTS = {
    "nexent-elasticsearch",
    "nexent-minio",
    "nexent-postgresql",
    "nexent-redis",
}
THREE_REPLICA_APPLICATIONS = {
    "nexent-web": {"/mnt/nexent"},
}
APPLICATION_SINGLE_REPLICA = {
    "nexent-mcp",
    "nexent-config",
    "nexent-gateway",
    "nexent-runtime",
    "nexent-supabase-kong",
    "nexent-supabase-auth",
    "nexent-supabase-db",
}
STARTUP_RECOVERY_DEPLOYMENTS = {
    "nexent-config",
    "nexent-runtime",
}
APPLICATION_PVCS = {
    "nexent-workspace",
    "nexent-skills",
    "nexent-memory-plugins",
    "nexent-logs",
    "nexent-project-config",
    "nexent-trajectory",
    "nexent-ssh-keys",
}
INFRASTRUCTURE_PVCS = {
    "nexent-elasticsearch",
    "nexent-postgresql",
    "nexent-redis",
    "nexent-minio",
}


def _run(
    command: list[str],
    *,
    check: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        check=check,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        env=env,
    )


def _run_in_pseudo_tty(
    command: list[str],
    *,
    env: dict[str, str],
    input_text: str,
) -> subprocess.CompletedProcess[str]:
    script = shutil.which("script")
    if script is None:
        pytest.skip("script is required for pseudo-TTY uninstall tests")
    return subprocess.run(
        [script, "-q", "-e", "-c", shlex.join(command), "/dev/null"],
        check=False,
        capture_output=True,
        text=True,
        input=input_text,
        timeout=60,
        env=env,
    )


@pytest.fixture(scope="module")
def chart_dirs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    if shutil.which("helm") is None:
        pytest.skip("helm is required for Kubernetes chart tests")

    destination = tmp_path_factory.mktemp("nexent-helm")
    charts = {
        "application": destination / "nexent",
        "infrastructure": destination / "nexent-infrastructure",
    }
    shutil.copytree(APPLICATION_CHART_SOURCE, charts["application"])
    shutil.copytree(INFRASTRUCTURE_CHART_SOURCE, charts["infrastructure"])

    helm_env = os.environ.copy()
    helm_env["HELM_REPOSITORY_CONFIG"] = str(destination / "repositories.yaml")
    helm_env["HELM_REPOSITORY_CACHE"] = str(destination / "repository-cache")
    for chart in charts.values():
        _run(["helm", "dependency", "update", str(chart)], env=helm_env)
    return charts


@pytest.fixture()
def isolated_k8s_project(tmp_path: Path) -> tuple[Path, dict[str, str], Path]:
    project = tmp_path / "project"
    shutil.copytree(PROJECT_ROOT / "deploy", project / "deploy")
    const_dir = project / "backend" / "contracts" / "constants"
    const_dir.mkdir(parents=True)
    shutil.copy2(PROJECT_ROOT / "backend" / "contracts" / "constants" / "environment.py", const_dir / "environment.py")
    shutil.copy2(PROJECT_ROOT / "VERSION", project / "VERSION")
    (project / "deploy" / "k8s" / "deploy.options").unlink(missing_ok=True)
    (project / "deploy" / "env" / ".env").write_text(
        'MINIO_ACCESS_KEY="test-access"\n'
        'MINIO_SECRET_KEY="test-secret"\n'
        'ELASTIC_PASSWORD="nexent@2025"\n'
        'NEXENT_POSTGRES_PASSWORD="nexent@4321"\n',
        encoding="utf-8",
    )

    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    mock_log = tmp_path / "commands.log"
    _write_executable(
        mock_bin / "helm",
        """#!/bin/bash
if [ "$1" = "template" ] && [ "$2" = "nexent-runtime-values" ]; then
  printf 'replicaCount: %s\\n' "${MOCK_CHART_RUNTIME_REPLICAS:-1}"
  exit 0
fi
printf 'helm %s\\n' "$*" >> "$MOCK_LOG"
case "$1" in
  list)
    if [[ "$*" == *--deployed* ]]; then
      if [ "${MOCK_APP_EXISTS:-false}" = true ]; then echo nexent; fi
      if [ "${MOCK_INFRA_EXISTS:-false}" = true ]; then echo nexent-infrastructure; fi
    fi
    exit 0 ;;
  template)
    if [ -n "${MOCK_RENDER_HELM:-}" ]; then exec "$MOCK_RENDER_HELM" "$@"; fi
    ;;
  status)
    if [ "$2" = "nexent-infrastructure" ] && [ "${MOCK_INFRA_EXISTS:-false}" = "true" ]; then exit 0; fi
    if [ "$2" = "nexent" ] && [ "${MOCK_APP_EXISTS:-false}" = "true" ]; then exit 0; fi
    exit 1
    ;;
  get)
    if [ "${MOCK_LEGACY_RELEASE:-false}" = "true" ]; then
      printf 'kind: Deployment\\nmetadata:\\n  name: nexent-elasticsearch\\n'
    fi
    exit 0
    ;;
  upgrade)
    if [ "$2" = "nexent" ] && [ "${MOCK_FAIL_DIRECT_UPGRADE:-false}" = "true" ]; then exit 1; fi
    exit 0
    ;;
  uninstall) exit 0 ;;
esac
exit 0
""",
    )
    _write_executable(
        mock_bin / "kubectl",
        """#!/bin/bash
printf 'kubectl %s\\n' "$*" >> "$MOCK_LOG"
if [[ "$*" == *"deployment/nexent-postgresql"*"migration psql"* ]]; then
  cat >/dev/null
  printf '{"legacy":false}\\n'
  exit 0
fi
case "$*" in
  "create configmap nexent-upgrade-lock "*) echo configmap/nexent-upgrade-lock; exit 0 ;;
  "get -n nexent namespace nexent -o json") echo '{"metadata":{"uid":"test-namespace"}}'; exit 0 ;;
  "get deployment nexent-config "*'.spec.template.spec.containers['*'.image'*)
    if [[ "$*" == *'.status.observedGeneration'*'.status.updatedReplicas'* ]]; then
      echo "${MOCK_CONFIG_ROLLOUT:-2:2:1:1:1:1}"
    fi
    echo "${MOCK_CONFIG_SIDECAR:-sidecar}=registry.test:5000/auxiliary:latest"
    echo "${MOCK_CONFIG_CONTAINER:-nexent-config}=registry.test:5000/management:${MOCK_CONFIG_TAG:-v2.8.3}"
    exit 0 ;;
  "get deployments "*) echo "nexent-config old-image"; exit 0 ;;
  "delete -n nexent -f "*) [ "${MOCK_FAIL_JOB_CLEANUP:-}" != true ]; exit $? ;;
  "create -n nexent -f "*) [ "${MOCK_FAIL_JOB_CREATE:-}" != true ]; exit $? ;;
esac
if [ "$1" = "get" ] && [ "$2" = "namespace" ]; then exit 1; fi
if [ "$1" = "get" ] && [ "$2" = "pvc" ]; then
  if [ "${MOCK_RUNTIME_STORAGE:-}" = "missing" ]; then exit 1; fi
  case "${MOCK_RUNTIME_STORAGE:-}" in
    pending) printf 'Pending::ReadWriteMany,' ;;
    rwo) printf 'Bound:pv-%s:ReadWriteOnce,' "$3" ;;
    *) printf 'Bound:pv-%s:ReadWriteMany,' "$3" ;;
  esac
  if [[ "$*" == *'.spec.volumeMode'* ]]; then
    case "${MOCK_RUNTIME_STORAGE:-}" in
      pvc-block) printf ':Block' ;;
      omitted-volume-mode) printf ':' ;;
      *) printf ':Filesystem' ;;
    esac
  fi
  exit 0
fi
if [ "$1" = "get" ] && [ "$2" = "pv" ] && [[ "$3" == pv-* ]]; then
  if [[ "$*" == *'.spec.volumeMode'* ]]; then
    case "${MOCK_RUNTIME_STORAGE:-}" in
      pv-block) volume_mode='Block' ;;
      omitted-volume-mode) volume_mode='' ;;
      *) volume_mode='Filesystem' ;;
    esac
    field=":$volume_mode"
  else
    field=''
  fi
  if [[ "$*" == *'.spec.hostPath.path'* ]]; then
    host_path=''
    if [ "${MOCK_RUNTIME_STORAGE:-}" = "hostpath" ]; then host_path='/var/lib/nexent'; fi
    field="$field:$host_path"
  fi
  case "${MOCK_RUNTIME_STORAGE:-}" in
    local) printf 'Bound:ReadWriteMany,%s:/var/lib/nexent' "$field" ;;
    wrong-pv-mode) printf 'Bound:ReadWriteOnce,%s:' "$field" ;;
    unavailable) exit 1 ;;
    *) printf 'Bound:ReadWriteMany,%s:' "$field" ;;
  esac
  exit 0
fi
if [ "$1" = "get" ] && [ "$2" = "pv" ]; then exit 1; fi
if [ "$1" = "get" ] && [ "$2" = "deployment" ]; then
  if [[ "$*" == *observedGeneration* ]]; then
    printf '2:2:0:'
    exit 0
  fi
  if [ "$3" = "nexent-config" ] && [[ "$*" == *"/release-name"*".spec.replicas"* ]]; then
    if [ "${MOCK_MISSING_CONFIG:-false}" = "true" ]; then exit 1; fi
    printf '%s:%s:%s' "${MOCK_CONFIG_OWNER:-nexent}" "${MOCK_CONFIG_NAMESPACE:-nexent}" "${MOCK_CONFIG_REPLICAS:-1}"
    if [[ "$*" == *readyReplicas* ]]; then printf ':%s' "${MOCK_CONFIG_READY:-1}"; fi
    exit 0
  fi
  if [ "${MOCK_APP_EXISTS:-false}" = "true" ]; then printf 'deployment/%s\\n' "$3"; fi
  exit 0
fi
if [ "$1" = "scale" ] && [ "${MOCK_FAIL_SCALE:-false}" = "true" ]; then exit 1; fi
if [ "$1" = "get" ] && [ "$2" = "jobs" ]; then
  if [[ "$*" == *'app in (nexent-system-bootstrap,nexent-runtime-maintenance'* ]]; then
    if [[ "$*" == *'nexent-sql-migrate)'* ]] && [ "${MOCK_FAIL_SQL_WRITER:-false}" = true ]; then
      echo 'nexent-sql-migrate-prior::'
    fi
    if [ "${MOCK_FAIL_PREVIOUS_WRITER:-false}" = "true" ]; then printf 'nexent-runtime-maintenance-prior::\\n'; fi
  else
    printf 'nexent-system-bootstrap-test\\n'
  fi
  exit 0
fi
if [ "$1" = "get" ] && [ "$2" = "job" ]; then
  if [ "${MOCK_FAIL_BOOTSTRAP:-false}" = "true" ]; then printf '1';
  elif [[ "$*" == *succeeded* ]]; then printf '1:'; fi
  exit 0
fi
if [ "$1" = "get" ] && [ "$2" = "pods" ]; then
  case "$*" in
    *job-name=nexent-system-bootstrap-test*) printf 'nexent-bootstrap-pod\\n'; exit 0 ;;
    *'-o name'*) exit 0 ;;
    *app=nexent-config*) printf 'nexent-config-test\n'; exit 0 ;;
  esac
fi
if [ "$1" = "get" ] && [ "$2" = "secret" ]; then
  case "$*" in
    *nexent-infrastructure-secrets*ELASTIC_PASSWORD*) printf 'bmV4ZW50QDIwMjU='; exit 0 ;;
  esac
  exit 1
fi
if [ "$1" = "cp" ]; then
  if [ "${MOCK_FAIL_OFFICIAL_COPY:-false}" = "true" ]; then exit 1; fi
  exit 0
fi
if [ "$1" = "rollout" ]; then
  case "$*" in
    *"${MOCK_FAIL_ROLLOUT:-__none__}"*) exit 1 ;;
  esac
  exit 0
fi
if [ "$1" = "exec" ]; then
  if [[ "$*" == *"deployment/nexent-postgresql"*"runtime-deploy-lock psql"* ]]; then
    IFS= read -r postgres_password || exit 1
    while IFS= read -r query; do
      printf 'db %s\\n' "$query" >> "$MOCK_LOG"
      case "$query" in
        *pg_try_advisory_lock*)
          if [ "${MOCK_FAIL_LOCK:-false}" = "true" ]; then printf 'busy\\n'; else printf '123\\n'; fi ;;
        *pg_locks*)
          if [ "${MOCK_FAIL_LOCK_LOSS:-false}" = "true" ] && grep -Fq '.status.succeeded' "$MOCK_LOG"; then exit 1; fi
          if [ "${MOCK_FAIL_DIRECT_LOCK_LOSS:-false}" = "true" ] &&
              grep -Fq 'kubectl rollout status deployment/nexent-web ' "$MOCK_LOG"; then exit 1; fi
          printf '123\\n' ;;
      esac
    done
    exit 0
  fi
  if [[ "$*" == *"sha256sum ./*.zip"* ]]; then
    if [ "${MOCK_FAIL_OFFICIAL_CHECKSUM:-false}" = "true" ]; then
      printf 'invalid-checksum  ./invalid.zip\n'
    else
      (cd "$MOCK_OFFICIAL_SKILLS_DIR" && sha256sum ./*.zip | LC_ALL=C sort)
    fi
    exit 0
  fi
  if [[ "$*" == *'if mv "$staging_dir" "$target_dir"; then'* ]]; then
    if [ "${MOCK_FAIL_OFFICIAL_PROMOTE:-false}" = "true" ]; then exit 1; fi
    exit 0
  fi
  case "$*" in
    *_cluster/health*) printf '{"status":"yellow"}'; exit 0 ;;
    *_security/api_key*)
      if [ "${MOCK_FAIL_ES_INIT:-false}" = "true" ]; then printf '{"error":"failed"}'; else printf '{"encoded":"test-api-key"}'; fi
      exit 0
      ;;
    *_security/_authenticate*) printf '200'; exit 0 ;;
  esac
  exit 0
fi
exit 0
""",
    )
    _write_executable(mock_bin / "docker", "#!/bin/bash\nexit 0\n")

    env = os.environ.copy()
    env.pop("ELASTICSEARCH_API_KEY", None)
    env["PATH"] = f"{mock_bin}:{env['PATH']}"
    env["MOCK_LOG"] = str(mock_log)
    env["MOCK_OFFICIAL_SKILLS_DIR"] = str(
        project / "deploy" / "docker" / "assets" / "official-skills-zip"
    )
    env["NEXENT_SYNC_ES_KEY_TO_ENV"] = "false"
    return project, env, mock_log


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def _instrument_shell_function(path: Path, function_name: str) -> None:
    content = path.read_text(encoding="utf-8")
    signature = f"{function_name}() {{"
    assert content.count(signature) == 1
    instrumented_signature = (
        f"{signature}\n"
        f"  printf 'instrument {function_name} %s\\n' \"${{1:-}}\" >> \"$MOCK_LOG\""
    )
    path.write_text(content.replace(signature, instrumented_signature, 1), encoding="utf-8")


def _application_dynamic_args() -> list[str]:
    return [
        "--set",
        "nexent-common.secrets.jwtSecret=helm-test-fixture-not-a-deployment-secret",
        "--set",
        "global.sharedStorage.mode=dynamic",
        "--set",
        "global.sharedStorage.storageClassName=rwx-storage",
        "--set",
        "nexent-supabase-db.persistence.mode=dynamic",
        "--set",
        "nexent-supabase-db.persistence.storageClassName=rwx-storage",
    ]


def _infrastructure_dynamic_args() -> list[str]:
    args: list[str] = []
    for component in sorted(INFRASTRUCTURE_DEPLOYMENTS):
        args.extend(
            [
                "--set",
                f"{component}.persistence.mode=dynamic",
                "--set",
                f"{component}.persistence.storageClassName=rwx-storage",
            ]
        )
    return args


def _application_existing_args() -> list[str]:
    return [
        "--set",
        "global.sharedStorage.mode=existing",
        "--set",
        "global.sharedStorage.workspace.existingClaim=prod-nexent-workspace",
        "--set",
        "global.sharedStorage.skills.existingClaim=prod-nexent-skills",
        "--set",
        "global.sharedStorage.projectConfig.existingClaim=prod-nexent-project-config",
        "--set",
        "nexent-supabase-db.persistence.mode=existing",
        "--set",
        "nexent-supabase-db.persistence.existingClaim=prod-nexent-supabase-db",
    ]


def _infrastructure_existing_args() -> list[str]:
    args: list[str] = []
    for component in sorted(INFRASTRUCTURE_DEPLOYMENTS):
        args.extend(
            [
                "--set",
                f"{component}.persistence.mode=existing",
                "--set",
                f"{component}.persistence.existingClaim=prod-{component}",
            ]
        )
    return args


def _template(chart: Path, release: str, args: list[str]) -> subprocess.CompletedProcess[str]:
    baseline = [
        "--set", "global.sandboxNetworkPolicyVerified=true",
        "--set", "nexent-runtime.replicaCount=1",
        "--set", "nexent-common.secrets.jwtSecret=helm-test-fixture-not-a-deployment-secret",
    ] if chart.name == "nexent" else []
    return _run(["helm", "template", release, str(chart), *baseline, *args], check=False)


def _documents(rendered: str) -> list[dict]:
    return [document for document in yaml.safe_load_all(rendered) if isinstance(document, dict)]


@pytest.mark.parametrize("filename", ["docker-compose.yml", "docker-compose.prod.yml"])
def test_compose_waits_for_sql_applied_by_deployment_bootstrap(filename: str) -> None:
    path = PROJECT_ROOT / "deploy/docker/compose" / filename
    services = yaml.safe_load(path.read_text(encoding="utf-8"))["services"]
    assert "nexent-sql-migrate" not in services
    assert all("nexent-sql-migrate" not in service.get("depends_on", {}) for service in services.values())
    assert "healthcheck" in services["nexent-management"]
    for name in ("nexent-management", "nexent-runtime"):
        service = services[name]
        assert service["environment"]["NEXENT_SQL_STARTUP_MODE"] == "wait"
        assert service["depends_on"]["nexent-postgresql"]["condition"] == "service_started"
        assert service["depends_on"]["nexent-elasticsearch"]["condition"] == "service_healthy"
        assert "../../sql:/opt/nexent/sql:ro" in service["volumes"]
    assert "nexent-management" not in services["nexent-runtime"]["depends_on"]
    assert "nexent-management" not in services["nexent-gateway"]["depends_on"]
    mcp = services["nexent-mcp"]
    assert mcp["depends_on"]["nexent-management"]["condition"] == "service_healthy"
    assert not any("/opt/nexent/sql" in str(volume) for volume in mcp.get("volumes", []))


@pytest.mark.parametrize(("configured", "expected"), [
    (None, "http://nexent-config:5010"),
    ("http://nexent-management:5010/", "http://nexent-config:5010"),
    ("https://management.example.internal:5010", "https://management.example.internal:5010"),
])
def test_runtime_callback_uses_helm_service_or_explicit_override(chart_dirs, configured, expected):
    from dotenv import dotenv_values

    args = [*_application_dynamic_args(), "--set", "global.sandboxProvider=docker"]
    if configured is None:
        example = dotenv_values(PROJECT_ROOT / "deploy/env/.env.example", interpolate=False)
        configured = example.get("MANAGEMENT_AGENTOS_URL")
    if configured is not None:
        encoded = base64.b64encode(configured.encode()).decode()
        args.extend(["--set-string", f"nexent-common.envFiles.rootData.MANAGEMENT_AGENTOS_URL={encoded}"])
    rendered = _template(chart_dirs["application"], "nexent", args)
    assert rendered.returncode == 0, rendered.stderr
    documents = {(d["kind"], d["metadata"]["name"]): d for d in _documents(rendered.stdout)}
    runtime = documents["Deployment", "nexent-runtime"]["spec"]["template"]["spec"]["containers"][0]
    key = "MANAGEMENT_AGENTOS_URL"
    effective = {}
    for source in runtime["envFrom"]:
        if "configMapRef" in source:
            effective.update(documents["ConfigMap", source["configMapRef"]["name"]]["data"])
        if "secretRef" in source:
            data = documents["Secret", source["secretRef"]["name"]]["data"] or {}
            if key in data:
                effective[key] = base64.b64decode(data[key]).decode()
    assert ("Service", "nexent-config") in documents
    assert effective[key] == expected


def test_helm_sql_is_migrated_independently_of_management(chart_dirs: dict[str, Path]) -> None:
    rendered = _template(chart_dirs["application"], "nexent", [
        *_application_dynamic_args(), "--set", "global.sandboxProvider=docker",
        "--set-file", f"nexent-common.sqlFiles.init={(PROJECT_ROOT / 'deploy/sql/init.sql').as_posix()}",
    ])
    assert rendered.returncode == 0, rendered.stderr
    docs = _documents(rendered.stdout)
    sql_config = next(document for document in docs
                      if document.get("kind") == "ConfigMap" and document["metadata"]["name"] == "nexent-sql-files")
    assert sql_config["data"]["init.sql"].strip() == (PROJECT_ROOT / "deploy/sql/init.sql").read_text(encoding="utf-8").strip()
    job = next(document for document in docs if document.get("kind") == "Job"
               and document["metadata"]["labels"].get("app") == "nexent-sql-migrate")
    pod = job["spec"]["template"]["spec"]
    migrator = pod["containers"][0]
    assert migrator["command"] == ["/opt/nexent/scripts/start-backend.sh", "true"]
    assert migrator["envFrom"] == [
        {"configMapRef": {"name": "nexent-config"}},
        {"secretRef": {"name": "nexent-env"}},
        {"secretRef": {"name": "nexent-monitoring-env"}},
        {"secretRef": {"name": "nexent-secrets"}},
    ]
    migrator_env = {item["name"]: item.get("value") for item in migrator["env"]}
    assert migrator_env["NEXENT_SQL_STARTUP_MODE"] == "migrate"
    assert migrator_env["NEXENT_SQL_SKIP_IF_CURRENT"] == "true"
    assert migrator["volumeMounts"] == [{"name": "nexent-sql-files", "mountPath": "/opt/nexent/sql", "readOnly": True}]
    assert pod["automountServiceAccountToken"] is False

    deployments = {
        document["metadata"]["name"]: document for document in docs if document.get("kind") == "Deployment"
    }
    for name in ("nexent-config", "nexent-runtime", "nexent-mcp"):
        pod = deployments[name]["spec"]["template"]["spec"]
        container = pod["containers"][0]
        env = {item["name"]: item.get("value") for item in container["env"]}
        wait_for_sql = name in {"nexent-config", "nexent-runtime"}
        assert env["NEXENT_SQL_STARTUP_MODE"] == ("wait" if wait_for_sql else "off")
        mounts = {item["mountPath"] for item in container.get("volumeMounts", [])}
        assert ("/opt/nexent/sql" in mounts) == wait_for_sql
        sql_volumes = [item for item in pod.get("volumes", []) if item.get("name") == "nexent-sql-files"]
        assert bool(sql_volumes) == wait_for_sql
        dependencies = {item["name"]: item for item in pod.get("initContainers", [])}
        if wait_for_sql:
            assert "wait-for-management" not in dependencies
        else:
            assert "http://nexent-config:5010/health/ready" in dependencies["wait-for-management"]["command"][-1]

    infrastructure = _template(chart_dirs["infrastructure"], "nexent-infrastructure", _infrastructure_dynamic_args())
    assert infrastructure.returncode == 0, infrastructure.stderr
    postgres = next(document for document in _documents(infrastructure.stdout)
                    if document.get("kind") == "Deployment" and document["metadata"]["name"] == "nexent-postgresql")
    mounts = postgres["spec"]["template"]["spec"]["containers"][0]["volumeMounts"]
    assert all(not item["mountPath"].startswith("/docker-entrypoint-initdb.d") for item in mounts)


def test_helm_renders_the_migration_job_when_management_is_disabled(chart_dirs: dict[str, Path]) -> None:
    rendered = _template(chart_dirs["application"], "runtime-only", [
        *_application_dynamic_args(), "--set", "global.sandboxProvider=docker",
        "--set", "nexent-config.enabled=false", "--set", "nexent-mcp.enabled=false",
        "--set", "nexent-data-process.enabled=false", "--set", "nexent-runtime.images.backend.tag=runtime-release",
    ])
    assert rendered.returncode == 0, rendered.stderr
    docs = _documents(rendered.stdout)
    assert not any(doc.get("kind") == "Deployment" and doc["metadata"]["name"] == "nexent-config" for doc in docs)
    job, = [doc for doc in docs if doc.get("kind") == "Job"]
    migrator = job["spec"]["template"]["spec"]["containers"][0]
    assert migrator["image"].endswith(":runtime-release")
    assert migrator["command"] == ["/opt/nexent/scripts/start-backend.sh", "true"]
    assert migrator["envFrom"] == [
        {"configMapRef": {"name": "nexent-config"}},
        {"secretRef": {"name": "nexent-env"}},
        {"secretRef": {"name": "nexent-monitoring-env"}},
        {"secretRef": {"name": "nexent-secrets"}},
    ]
    assert {entry["name"] for entry in migrator["env"]} == {
        "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_USER", "POSTGRES_DB",
        "NEXENT_POSTGRES_PASSWORD", "NEXENT_SQL_SKIP_IF_CURRENT",
        "NEXENT_SQL_STARTUP_MODE",
    }


def _resource_ids(documents: list[dict]) -> set[tuple[str, str, str, str]]:
    return {
        (
            document.get("apiVersion", ""),
            document.get("kind", ""),
            document.get("metadata", {}).get("namespace", ""),
            document.get("metadata", {}).get("name", ""),
        )
        for document in documents
    }


def _deploy_command(project: Path, scope: str = "all") -> list[str]:
    return [
        "bash",
        str(project / "deploy" / "k8s" / "deploy.sh"),
        "--defaults",
        "--release-scope",
        scope,
        "--components",
        "infrastructure,application",
        "--image-source",
        "local-latest",
        "--persistence-mode",
        "dynamic",
        "--storage-class",
        "rwx-storage",
        "--wait-timeout",
        "1",
    ]


def test_dynamic_and_existing_storage_lint_and_template(chart_dirs: dict[str, Path]) -> None:
    cases = (
        (chart_dirs["application"], "nexent", _application_dynamic_args()),
        (chart_dirs["application"], "nexent", _application_existing_args()),
        (chart_dirs["infrastructure"], "nexent-infrastructure", _infrastructure_dynamic_args()),
        (chart_dirs["infrastructure"], "nexent-infrastructure", _infrastructure_existing_args()),
    )
    for chart, release, args in cases:
        lint = _run(["helm", "lint", str(chart), *args], check=False)
        rendered = _template(chart, release, args)
        assert lint.returncode == 0, lint.stdout + lint.stderr
        assert rendered.returncode == 0, rendered.stdout + rendered.stderr


def test_releases_have_disjoint_resource_ownership(chart_dirs: dict[str, Path]) -> None:
    application = _template(chart_dirs["application"], "nexent", _application_dynamic_args())
    infrastructure = _template(
        chart_dirs["infrastructure"],
        "nexent-infrastructure",
        _infrastructure_dynamic_args(),
    )
    assert application.returncode == 0, application.stderr
    assert infrastructure.returncode == 0, infrastructure.stderr

    application_documents = _documents(application.stdout)
    infrastructure_documents = _documents(infrastructure.stdout)
    assert not (_resource_ids(application_documents) & _resource_ids(infrastructure_documents))

    application_deployments = {
        item["metadata"]["name"]
        for item in application_documents
        if item.get("kind") == "Deployment"
    }
    infrastructure_deployments = {
        item["metadata"]["name"]
        for item in infrastructure_documents
        if item.get("kind") == "Deployment"
    }
    assert application_deployments == APPLICATION_DEPLOYMENTS
    assert infrastructure_deployments == INFRASTRUCTURE_DEPLOYMENTS


def test_elasticsearch_api_key_is_application_secret_only(
    chart_dirs: dict[str, Path],
) -> None:
    application = _template(
        chart_dirs["application"],
        "nexent",
        [
            *_application_dynamic_args(),
            "--set",
            "nexent-common.secrets.elasticsearchApiKey=test-api-key",
        ],
    )
    infrastructure = _template(
        chart_dirs["infrastructure"],
        "nexent-infrastructure",
        _infrastructure_dynamic_args(),
    )
    application_secrets = {
        item["metadata"]["name"]: item["data"]
        for item in _documents(application.stdout)
        if item.get("kind") == "Secret"
    }
    infrastructure_secrets = {
        item["metadata"]["name"]: item["data"]
        for item in _documents(infrastructure.stdout)
        if item.get("kind") == "Secret"
    }
    assert "ELASTICSEARCH_API_KEY" in application_secrets["nexent-secrets"]
    assert "ELASTIC_PASSWORD" not in application_secrets["nexent-secrets"]
    assert "ELASTICSEARCH_API_KEY" not in infrastructure_secrets[
        "nexent-infrastructure-secrets"
    ]
    assert "ELASTIC_PASSWORD" in infrastructure_secrets["nexent-infrastructure-secrets"]


def test_config_reads_official_skills_from_workspace_only(
    chart_dirs: dict[str, Path],
) -> None:
    rendered = _template(chart_dirs["application"], "nexent", _application_dynamic_args())
    assert rendered.returncode == 0, rendered.stderr

    documents = _documents(rendered.stdout)
    assert not any(
        document.get("kind") == "ConfigMap"
        and document["metadata"]["name"] == "nexent-official-skills"
        for document in documents
    )

    deployments = {
        document["metadata"]["name"]: document
        for document in documents
        if document.get("kind") == "Deployment"
    }
    for deployment_name, deployment in deployments.items():
        pod_spec = deployment["spec"]["template"]["spec"]
        mounts = {
            mount["name"]: mount
            for container in pod_spec["containers"]
            for mount in container.get("volumeMounts", [])
        }
        volumes = {volume["name"]: volume for volume in pod_spec.get("volumes", [])}
        assert "nexent-official-skills" not in mounts
        assert "nexent-official-skills" not in volumes
        if deployment_name == "nexent-config":
            assert mounts["nexent-workspace"]["mountPath"] == "/mnt/nexent"
            assert volumes["nexent-workspace"]["persistentVolumeClaim"]["claimName"] == (
                "nexent-workspace"
            )


def test_dynamic_storage_class_applies_to_release_owned_pvcs(
    chart_dirs: dict[str, Path],
) -> None:
    cases = (
        (chart_dirs["application"], "nexent", _application_dynamic_args(), APPLICATION_PVCS),
        (
            chart_dirs["infrastructure"],
            "nexent-infrastructure",
            _infrastructure_dynamic_args(),
            INFRASTRUCTURE_PVCS,
        ),
    )
    for chart, release, args, expected_claims in cases:
        rendered = _template(chart, release, args)
        claims = {
            document["metadata"]["name"]: document
            for document in _documents(rendered.stdout)
            if document.get("kind") == "PersistentVolumeClaim"
        }
        assert set(claims) == expected_claims
        assert all(
            claim["spec"]["storageClassName"] == "rwx-storage"
            for claim in claims.values()
        )


def test_nodeport_service_defaults_render_without_explicit_ports(chart_dirs: dict[str, Path]) -> None:
    application_args = [*_application_dynamic_args()]
    for component in (
        "nexent-config",
        "nexent-mcp",
        "nexent-runtime",
        "nexent-supabase-auth",
        "nexent-supabase-db",
        "nexent-supabase-kong",
    ):
        application_args.extend(["--set", f"{component}.service.type=NodePort"])

    infrastructure_args = [*_infrastructure_dynamic_args()]
    for component in INFRASTRUCTURE_DEPLOYMENTS:
        infrastructure_args.extend(["--set", f"{component}.service.type=NodePort"])

    application = _template(chart_dirs["application"], "nexent", application_args)
    infrastructure = _template(
        chart_dirs["infrastructure"],
        "nexent-infrastructure",
        infrastructure_args,
    )

    assert application.returncode == 0, application.stderr
    assert infrastructure.returncode == 0, infrastructure.stderr


@pytest.mark.parametrize("component", sorted(INFRASTRUCTURE_DEPLOYMENTS))
def test_infrastructure_existing_storage_requires_each_claim(
    chart_dirs: dict[str, Path], component: str
) -> None:
    rendered = _template(
        chart_dirs["infrastructure"],
        "nexent-infrastructure",
        [*_infrastructure_existing_args(), "--set", f"{component}.persistence.existingClaim="],
    )
    assert rendered.returncode != 0
    assert f"{component}.persistence.existingClaim is required" in rendered.stderr


@pytest.mark.parametrize("component", sorted(INFRASTRUCTURE_DEPLOYMENTS))
def test_infrastructure_components_cannot_be_scaled(
    chart_dirs: dict[str, Path], component: str
) -> None:
    rendered = _template(
        chart_dirs["infrastructure"],
        "nexent-infrastructure",
        [*_infrastructure_dynamic_args(), "--set", f"{component}.replicaCount=2"],
    )
    assert rendered.returncode != 0
    assert f"{component} must remain single-replica" in rendered.stderr


def test_single_replica_recovery_deployments_use_recreate(
    chart_dirs: dict[str, Path],
) -> None:
    rendered = _template(
        chart_dirs["application"],
        "nexent",
        _application_dynamic_args(),
    )
    assert rendered.returncode == 0, rendered.stderr

    deployments = {
        document["metadata"]["name"]: document
        for document in _documents(rendered.stdout)
        if document.get("kind") == "Deployment"
    }
    for component in STARTUP_RECOVERY_DEPLOYMENTS:
        spec = deployments[component]["spec"]
        assert spec["replicas"] == 1
        assert spec["strategy"] == {"type": "Recreate"}


@pytest.mark.parametrize("component", sorted(STARTUP_RECOVERY_DEPLOYMENTS - {"nexent-runtime"}))
def test_other_startup_recovery_deployments_cannot_be_scaled(
    chart_dirs: dict[str, Path],
    component: str,
) -> None:
    rendered = _template(
        chart_dirs["application"],
        "nexent",
        [*_application_dynamic_args(), "--set", f"{component}.replicaCount=2"],
    )
    assert rendered.returncode != 0
    assert f"{component} must remain single-replica" in rendered.stderr


@pytest.mark.parametrize("component", sorted(STARTUP_RECOVERY_DEPLOYMENTS))
def test_startup_recovery_deployments_require_recreate(
    chart_dirs: dict[str, Path],
    component: str,
) -> None:
    rendered = _template(
        chart_dirs["application"],
        "nexent",
        [
            *_application_dynamic_args(),
            "--set",
            f"{component}.strategy.type=RollingUpdate",
        ],
    )
    assert rendered.returncode != 0
    assert (
        f"{component} strategy.type must be Recreate"
        in rendered.stderr
    )


@pytest.mark.parametrize("network_verified", [False, True])
def test_fixed_runtime_replicas_render_with_kubernetes_system_sandbox(
    chart_dirs: dict[str, Path], network_verified: bool,
) -> None:
    rendered = _template(
        chart_dirs["application"],
        "nexent",
        [
            *_application_dynamic_args(),
            "--set", "global.sandboxProvider=kubernetes",
            "--set", f"global.sandboxNetworkPolicyVerified={str(network_verified).lower()}",
            "--set", "nexent-runtime.replicaCount=3",
        ],
    )
    if not network_verified:
        assert rendered.returncode != 0
        assert "requires an enforced NetworkPolicy" in rendered.stderr
        return

    assert rendered.returncode == 0, rendered.stderr
    resources = _documents(rendered.stdout)
    runtime = next(doc for doc in resources if doc["kind"] == "Deployment" and doc["metadata"]["name"] == "nexent-runtime")
    assert runtime["spec"]["replicas"] == 3
    assert runtime["spec"]["strategy"] == {"type": "Recreate"}
    pod = runtime["spec"]["template"]["spec"]
    assert pod["serviceAccountName"] == "nexent-runtime-sandbox"
    container = pod["containers"][0]
    assert container["resources"]["limits"] == {"cpu": 2, "memory": "2Gi"}
    assert container["resources"]["requests"] == {"cpu": "500m", "memory": "256Mi"}
    assert container["startupProbe"]["httpGet"] == {"path": "/health/live", "port": 5014}
    assert container["livenessProbe"] == {
        "tcpSocket": {"port": 5014}, "initialDelaySeconds": 10, "periodSeconds": 10,
    }
    assert container["readinessProbe"] == {
        "tcpSocket": {"port": 5014}, "initialDelaySeconds": 5, "periodSeconds": 5,
    }
    env = {entry["name"]: entry for entry in container["env"]}
    assert env["NEXENT_SANDBOX_PROVIDER"]["value"] == "kubernetes"
    assert env["NEXENT_SANDBOX_DEFAULT_LEVEL"]["value"] == "kubernetes"
    assert env["NEXENT_SANDBOX_DEFAULT_SCOPE"]["value"] == "system"
    assert env["NEXENT_RECOVERY_MODE"]["value"] == "fixed_replicas"
    assert env["NEXENT_RUNTIME_POD_UID"]["valueFrom"]["fieldRef"]["fieldPath"] == "metadata.uid"
    assert any(doc["kind"] == "NetworkPolicy" and doc["metadata"]["name"] == "nexent-sandbox-control" for doc in resources)


def test_stateless_web_can_still_be_scaled(chart_dirs: dict[str, Path]) -> None:
    rendered = _template(
        chart_dirs["application"],
        "nexent",
        [*_application_dynamic_args(), "--set", "nexent-web.replicaCount=2"],
    )
    assert rendered.returncode == 0, rendered.stderr
    web = next(
        document
        for document in _documents(rendered.stdout)
        if document.get("kind") == "Deployment"
        and document["metadata"]["name"] == "nexent-web"
    )
    assert web["spec"]["replicas"] == 2


def test_deploy_and_uninstall_scripts_have_valid_shell_syntax() -> None:
    for script in ("deploy.sh", "init-elasticsearch.sh", "uninstall.sh"):
        result = _run(
            ["bash", "-n", str(PROJECT_ROOT / "deploy" / "k8s" / script)],
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("component", "port"),
    (("nexent-config", 5010), ("nexent-runtime", 5014), ("nexent-gateway", 5013)),
)
def test_backend_charts_declare_delayed_process_health_probes(component: str, port: int) -> None:
    chart = APPLICATION_CHART_SOURCE / "charts" / component
    deployment = (chart / "templates" / "deployment.yaml").read_text(encoding="utf-8")
    if component == "nexent-config":
        assert 'include "nexent-config.podSpec"' in deployment
        deployment = (chart / "templates" / "_pod-spec.tpl").read_text(encoding="utf-8")
    values = yaml.safe_load((chart / "values.yaml").read_text(encoding="utf-8"))

    assert deployment.count("path: /health/live") == (1 if component == "nexent-runtime" else 2)
    if component == "nexent-runtime":
        assert deployment.count("tcpSocket:") == 2
        assert "path: /health/ready" not in deployment
    else:
        assert "path: /health/ready" in deployment
    assert f"port: {port}" in deployment
    assert "initialDelaySeconds: {{ .Values.probes.startup.initialDelaySeconds }}" in deployment
    assert values["probes"]["startup"] == {
        "initialDelaySeconds": 30,
        "periodSeconds": 5,
        "timeoutSeconds": 2,
        "failureThreshold": 60,
    }


def test_web_chart_declares_delayed_startup_probe() -> None:
    chart = APPLICATION_CHART_SOURCE / "charts" / "nexent-web"
    deployment = (chart / "templates" / "deployment.yaml").read_text(encoding="utf-8")
    values = yaml.safe_load((chart / "values.yaml").read_text(encoding="utf-8"))

    assert deployment.count("path: /") == 3
    assert "initialDelaySeconds: {{ .Values.probes.startup.initialDelaySeconds }}" in deployment
    assert values["probes"]["startup"] == {
        "initialDelaySeconds": 30,
        "periodSeconds": 5,
        "timeoutSeconds": 2,
        "failureThreshold": 60,
    }


@pytest.mark.parametrize("mode,scheme", [("disabled", "HTTP"), ("self-signed", "HTTPS"), ("custom", "HTTPS")])
def test_web_exposes_one_port_and_matching_probes(chart_dirs, mode, scheme):
    args = [*_application_dynamic_args(), "--set", f"global.webHttpsMode={mode}",
            "--set", "global.webBasePath=/team/web", "--set-string", "nexent-web.config.authCookieSecure=false"]
    if scheme == "HTTPS":
        args.extend(["--set", "nexent-web.tls.cert=test-cert,nexent-web.tls.key=test-key"])
    rendered = _template(chart_dirs["application"], "nexent", args)
    assert rendered.returncode == 0, rendered.stderr
    resources = {(x["kind"], x["metadata"]["name"]): x for x in _documents(rendered.stdout)}
    assert ("Deployment", "nexent-nginx") not in resources
    assert all(kind != "Ingress" for kind, _ in resources)
    service = resources["Service", "nexent-web"]["spec"]
    assert service["type"] == "NodePort" and "allocateLoadBalancerNodePorts" not in service
    assert service["ports"] == [{"port": 3000, "targetPort": 3000, "nodePort": 30000, "name": "web"}]
    config = resources["ConfigMap", "nexent-config"]["data"]
    assert config["CAS_CALLBACK_BASE_URL"] == config["OAUTH_CALLBACK_BASE_URL"] == f"{scheme.lower()}://localhost:30000/team/web"
    deployment = resources["Deployment", "nexent-web"]["spec"]
    assert deployment["strategy"] == {"type": "Recreate"}
    web = deployment["template"]["spec"]["containers"][0]
    assert [entry["containerPort"] for entry in web["ports"]] == [3000]
    assert {
        "name": "nexent-web-routes", "mountPath": "/etc/nexent-web/routes.d", "readOnly": True,
    } in web["volumeMounts"]
    assert {
        "name": "nexent-web-routes", "configMap": {"name": "nexent-web-routes", "optional": True},
    } in deployment["template"]["spec"]["volumes"]
    assert ("ConfigMap", "nexent-web-routes") not in resources
    for probe in ("startupProbe", "livenessProbe", "readinessProbe"):
        assert web[probe]["httpGet"] == {"path": "/healthz", "port": 3000, "scheme": scheme}
    assert (("Secret", "nexent-web-tls") in resources) == (scheme == "HTTPS")
    gateway = resources["Deployment", "nexent-gateway"]["spec"]["template"]["spec"]["containers"][0]
    env = {item["name"]: item["value"] for item in gateway["env"] if "value" in item}
    assert env["NEXENT_AUTH_COOKIE_SECURE"] == str(scheme == "HTTPS").lower()


@pytest.mark.parametrize("service_type", ["ClusterIP", "LoadBalancer"])
def test_explicit_web_service_types_keep_the_cluster_port(chart_dirs, service_type):
    rendered = _template(chart_dirs["application"], "nexent", [
        *_application_dynamic_args(), "--set", f"nexent-web.services.web.type={service_type}",
        "--set", "nexent-common.config.oauth.callbackBaseUrl=https://oauth.example.test:3000",
        "--set", "nexent-common.config.cas.callbackBaseUrl=https://cas.example.test:3000",
    ])
    assert rendered.returncode == 0, rendered.stderr
    resources = {(doc["kind"], doc["metadata"]["name"]): doc for doc in _documents(rendered.stdout)}
    config = resources["ConfigMap", "nexent-config"]["data"]
    assert config["OAUTH_CALLBACK_BASE_URL"] == "https://oauth.example.test:3000"
    assert config["CAS_CALLBACK_BASE_URL"] == "https://cas.example.test:3000"
    service = resources["Service", "nexent-web"]["spec"]
    assert service["type"] == service_type
    assert service["ports"] == [{"port": 3000, "targetPort": 3000, "name": "web"}]
    if service_type == "LoadBalancer":
        assert service["allocateLoadBalancerNodePorts"] is False
    else:
        assert "allocateLoadBalancerNodePorts" not in service


def test_management_mounts_persistent_project_configuration(chart_dirs: dict[str, Path]) -> None:
    dynamic = _template(
        chart_dirs["application"],
        "nexent",
        _application_dynamic_args(),
    )
    assert dynamic.returncode == 0, dynamic.stderr
    management = next(
        document
        for document in _documents(dynamic.stdout)
        if document.get("kind") == "Deployment"
        and document["metadata"]["name"] == "nexent-config"
    )
    web = next(d for d in _documents(dynamic.stdout)
               if d.get("kind") == "Deployment" and d["metadata"]["name"] == "nexent-web")
    web_pod = web["spec"]["template"]["spec"]
    assert all(mount["name"] != "nexent-project-config" and mount["mountPath"] != "/mnt/nexent-data/project-config"
               for container in web_pod["containers"] for mount in container.get("volumeMounts", []))
    assert all(volume["name"] != "nexent-project-config" for volume in web_pod.get("volumes", []))
    container = management["spec"]["template"]["spec"]["containers"][0]
    assert all(("value" in item) != ("valueFrom" in item) for item in container["env"])
    env = {item["name"]: item["value"] for item in container["env"] if "value" in item}
    mounts = {item["name"]: item["mountPath"] for item in container["volumeMounts"]}
    volumes = {
        item["name"]: item["persistentVolumeClaim"]["claimName"]
        for item in management["spec"]["template"]["spec"]["volumes"] if "persistentVolumeClaim" in item
    }
    assert env["PROJECT_CONFIG_DIR"] == "/mnt/nexent-data/project-config"
    assert env["FILE_UPLOAD_SIZE_LIMIT"] == "10"
    assert mounts["nexent-project-config"] == "/mnt/nexent-data/project-config"
    assert volumes["nexent-project-config"] == "nexent-project-config"
    project_config_pvc = next(
        document
        for document in _documents(dynamic.stdout)
        if document.get("kind") == "PersistentVolumeClaim"
        and document["metadata"]["name"] == "nexent-project-config"
    )
    assert project_config_pvc["spec"]["resources"]["requests"]["storage"] == "1Gi"

    local = _template(chart_dirs["application"], "nexent", ["--set", "global.sharedStorage.mode=local,global.sandboxSingleNodeDevelopment=true"])
    assert local.returncode == 0, local.stderr
    project_config_pv = next(
        document
        for document in _documents(local.stdout)
        if document.get("kind") == "PersistentVolume"
        and document["metadata"]["name"] == "nexent-project-config-pv"
    )
    assert project_config_pv["spec"]["hostPath"]["path"] == (
        "/var/lib/nexent-data/project-config"
    )

    existing = _template(
        chart_dirs["application"],
        "nexent",
        _application_existing_args(),
    )
    assert existing.returncode == 0, existing.stderr
    existing_management = next(
        document
        for document in _documents(existing.stdout)
        if document.get("kind") == "Deployment"
        and document["metadata"]["name"] == "nexent-config"
    )
    existing_volume = next(
        item
        for item in existing_management["spec"]["template"]["spec"]["volumes"]
        if item["name"] == "nexent-project-config"
    )
    assert (
        existing_volume["persistentVolumeClaim"]["claimName"]
        == "prod-nexent-project-config"
    )


def test_deploy_renders_generated_values_once_after_summary(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
) -> None:
    project, env, mock_log = isolated_k8s_project
    common_script = project / "deploy" / "common" / "common.sh"
    deploy_script = project / "deploy" / "k8s" / "deploy.sh"
    for function_name in (
        "deployment_print_summary",
        "deployment_apply_image_source",
        "deployment_prepare_monitoring_env",
        "deployment_render_helm_values",
    ):
        _instrument_shell_function(common_script, function_name)
    for function_name in (
        "update_values_yaml",
        "render_k8s_runtime_config_values",
        "render_infrastructure_runtime_values",
        "render_persistence_values",
    ):
        _instrument_shell_function(deploy_script, function_name)
    env["DEPLOYMENT_LANG"] = "en"

    result = _run(_deploy_command(project), check=False, env=env)

    assert result.returncode == 0, result.stdout + result.stderr
    commands = mock_log.read_text(encoding="utf-8").splitlines()
    steps = [line.split()[1] for line in commands if line.startswith("instrument ")]
    assert steps.index("deployment_print_summary") < steps.index("update_values_yaml")
    assert sum(line.startswith("instrument deployment_apply_image_source ") for line in commands) == 1
    assert sum(line.startswith("instrument deployment_prepare_monitoring_env ") for line in commands) == 1
    helm_value_renders = [
        line for line in commands if line.startswith("instrument deployment_render_helm_values ")
    ]
    assert len(helm_value_renders) == 2
    assert any(line.endswith("/helm/nexent/generated-values.yaml") for line in helm_value_renders)
    assert any(line.endswith("/helm/nexent-infrastructure/generated-values.yaml") for line in helm_value_renders)
    assert sum(line.startswith("instrument render_k8s_runtime_config_values ") for line in commands) == 1
    assert sum(line.startswith("instrument render_infrastructure_runtime_values ") for line in commands) == 1
    assert sum(line.startswith("instrument render_persistence_values ") for line in commands) == 1

    application_chart = project / "deploy" / "k8s" / "helm" / "nexent"
    infrastructure_chart = project / "deploy" / "k8s" / "helm" / "nexent-infrastructure"
    generated_values = (application_chart / "generated-values.yaml").read_text(encoding="utf-8")
    runtime_values = (application_chart / "generated-runtime-values.yaml").read_text(encoding="utf-8")
    persistence_values = (application_chart / "generated-persistence-values.yaml").read_text(encoding="utf-8")
    for output_name in (
        "generated-values.yaml",
        "generated-runtime-values.yaml",
        "generated-persistence-values.yaml",
    ):
        assert (infrastructure_chart / output_name).stat().st_size > 0
    assert 'imageSource: "local-latest"' in generated_values
    assert "sqlFileNames:" in runtime_values
    assert 'fileUploadSizeLimit: "100"' in runtime_values
    assert 'mode: "dynamic"' in persistence_values
    assert 'storageClassName: "rwx-storage"' in persistence_values
    assert "projectConfig:" in persistence_values
    assert 'localPath: "/var/lib/nexent-data/project-config"' in persistence_values


def test_invalid_persistence_mode_fails_before_render_or_config_persistence(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
) -> None:
    project, env, mock_log = isolated_k8s_project
    command = _deploy_command(project)
    command[command.index("--persistence-mode") + 1] = "unsupported"
    _instrument_shell_function(project / "deploy" / "k8s" / "deploy.sh", "update_values_yaml")

    result = _run(command, check=False, env=env)

    assert result.returncode != 0
    assert "Unsupported persistence mode: unsupported" in result.stdout
    assert not mock_log.exists() or "instrument update_values_yaml" not in mock_log.read_text(encoding="utf-8")
    assert not (project / "deploy" / "k8s" / "deploy.options").exists()
    assert not mock_log.exists() or "helm " not in mock_log.read_text(encoding="utf-8")


def test_render_failure_does_not_persist_deploy_options_or_call_helm(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
) -> None:
    project, env, mock_log = isolated_k8s_project
    _instrument_shell_function(project / "deploy" / "k8s" / "deploy.sh", "update_values_yaml")
    (project / "deploy" / "sql" / "init.sql").unlink()

    result = _run(_deploy_command(project), check=False, env=env)

    assert result.returncode != 0
    assert "SQL init file not found" in result.stdout
    assert "instrument update_values_yaml" in mock_log.read_text(encoding="utf-8")
    assert not (project / "deploy" / "k8s" / "deploy.options").exists()
    assert not mock_log.exists() or "helm " not in mock_log.read_text(encoding="utf-8")


def test_default_deploy_bootstraps_while_paused_then_activates_application(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
) -> None:
    project, env, mock_log = isolated_k8s_project
    with (project / "deploy/env/.env").open("a", encoding="utf-8") as config:
        config.write("OAUTH_CALLBACK_BASE_URL=https://identity.example.test/web\n")
    result = _run(_deploy_command(project), check=False, env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    secrets_path = project / "deploy/k8s/helm/nexent/generated-secrets-values.yaml"
    root_data = yaml.safe_load(secrets_path.read_text(encoding="utf-8"))["nexent-common"]["envFiles"]["rootData"]
    assert base64.b64decode(root_data["CAS_CALLBACK_BASE_URL"]).decode() == "http://localhost:30000"
    assert base64.b64decode(root_data["OAUTH_CALLBACK_BASE_URL"]).decode() == "https://identity.example.test/web"
    commands = mock_log.read_text(encoding="utf-8").splitlines()

    infrastructure_helm = next(
        index
        for index, line in enumerate(commands)
        if line.startswith("helm upgrade --install nexent-infrastructure ")
    )
    readiness = [
        next(
            index
            for index, line in enumerate(commands)
            if f"rollout status deployment/{name}" in line
        )
        for name in (
            "nexent-elasticsearch",
            "nexent-postgresql",
            "nexent-redis",
            "nexent-minio",
        )
    ]
    es_initialization = next(
        index for index, line in enumerate(commands) if "_cluster/health" in line
    )
    application_helm = next(
        index
        for index, line in enumerate(commands)
        if line.startswith("helm upgrade --install nexent ")
    )
    application_readiness = [
        next(
            index
            for index, line in enumerate(commands)
            if f"rollout status deployment/{name}" in line
        )
        for name in (
            "nexent-config",
            "nexent-runtime",
            "nexent-mcp",
            "nexent-gateway",
            "nexent-web",
        )
    ]
    official_skills_copy = next(
        index for index, line in enumerate(commands) if line.startswith("kubectl cp ")
    )
    config_pod_lookup = next(
        line
        for line in commands
        if line.startswith("kubectl get pods ") and "job-name=nexent-system-bootstrap-test" in line
    )
    assert infrastructure_helm < min(readiness) <= max(readiness) < es_initialization
    assert es_initialization < application_helm
    upgrades = [index for index, line in enumerate(commands) if line.startswith("helm upgrade --install nexent ")]
    assert len(upgrades) == 2
    assert "global.businessPaused=true" in commands[upgrades[0]]
    assert "global.businessPaused=false" in commands[upgrades[1]]
    start_job = next(index for index, line in enumerate(commands) if "nexent-bootstrap-start" in line)
    assert application_helm < official_skills_copy < start_job < upgrades[1]
    assert upgrades[1] < min(application_readiness) <= max(application_readiness)
    assert "containerStatuses" in config_pod_lookup
    assert sum(line.startswith("kubectl cp ") for line in commands) == 1


def test_missing_official_skills_fails_before_helm(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
) -> None:
    project, env, mock_log = isolated_k8s_project
    shutil.rmtree(project / "deploy" / "docker" / "assets" / "official-skills-zip")

    result = _run(_deploy_command(project), check=False, env=env)

    assert result.returncode != 0
    assert "official skills directory not found" in result.stdout
    assert not mock_log.exists() or "helm " not in mock_log.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("failure_env", "expected_error"),
    (
        ("MOCK_FAIL_OFFICIAL_COPY", "failed to copy official skills"),
        ("MOCK_FAIL_OFFICIAL_CHECKSUM", "failed SHA-256 verification"),
        ("MOCK_FAIL_OFFICIAL_PROMOTE", "previous version was preserved"),
    ),
)
def test_official_skills_sync_failure_retains_pause_and_retry_activates_after_bootstrap(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
    failure_env: str,
    expected_error: str,
) -> None:
    project, env, mock_log = isolated_k8s_project
    _write_executable(
        project / "deploy" / "k8s" / "create-suadmin.sh",
        '#!/bin/bash\nprintf "suadmin\\n" >> "$MOCK_LOG"\n',
    )
    env["MOCK_INFRA_EXISTS"] = "true"
    env[failure_env] = "true"
    command = _deploy_command(project, "nexent")
    command[command.index("--components") + 1] = "application,supabase"

    failed = _run(command, check=False, env=env)

    assert failed.returncode != 0
    assert expected_error in failed.stdout
    failed_commands = mock_log.read_text(encoding="utf-8").splitlines()
    assert sum(line.startswith("helm upgrade --install nexent ") for line in failed_commands) == 1
    assert "suadmin" not in failed_commands

    mock_log.write_text("", encoding="utf-8")
    env[failure_env] = "false"
    retried = _run(command, check=False, env=env)

    assert retried.returncode == 0, retried.stdout + retried.stderr
    assert "Official skills synchronized" in retried.stdout
    retry_commands = mock_log.read_text(encoding="utf-8").splitlines()
    assert sum(line.startswith("helm upgrade --install nexent ") for line in retry_commands) == 2
    assert sum(line.startswith("kubectl cp ") for line in retry_commands) == 1
    assert retry_commands.count("suadmin") == 1
    official_skills_copy = next(
        index for index, line in enumerate(retry_commands) if line.startswith("kubectl cp ")
    )
    assert official_skills_copy < retry_commands.index("suadmin")


def test_deploy_without_application_component_skips_official_skills_sync(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
) -> None:
    project, env, mock_log = isolated_k8s_project
    env["MOCK_INFRA_EXISTS"] = "true"
    command = _deploy_command(project, "nexent")
    command[command.index("--components") + 1] = "infrastructure"

    result = _run(command, check=False, env=env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "kubectl cp " not in mock_log.read_text(encoding="utf-8")


@pytest.mark.parametrize("persistence_mode", ["local", "dynamic", "existing"])
def test_official_skills_sync_is_storage_mode_independent(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
    persistence_mode: str,
) -> None:
    project, env, mock_log = isolated_k8s_project
    env["MOCK_INFRA_EXISTS"] = "true"
    command = _deploy_command(project, "nexent")
    command[command.index("--persistence-mode") + 1] = persistence_mode
    storage_option_index = command.index("--storage-class")
    if persistence_mode == "local":
        del command[storage_option_index:storage_option_index + 2]
    elif persistence_mode == "existing":
        command[storage_option_index:storage_option_index + 2] = [
            "--existing-claim-prefix",
            "prod",
        ]

    result = _run(command, check=False, env=env)

    assert result.returncode == 0, result.stdout + result.stderr
    commands = mock_log.read_text(encoding="utf-8").splitlines()
    assert sum(line.startswith("kubectl cp ") for line in commands) == 1


@pytest.mark.parametrize(
    ("failure_env", "expected_error"),
    [
        ({"MOCK_FAIL_ROLLOUT": "nexent-postgresql"}, "Infrastructure is not ready"),
        ({"MOCK_FAIL_ES_INIT": "true"}, "API key initialization failed"),
    ],
)
def test_infrastructure_or_es_failure_prevents_application_release(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
    failure_env: dict[str, str],
    expected_error: str,
) -> None:
    project, env, mock_log = isolated_k8s_project
    env.update(failure_env)
    result = _run(_deploy_command(project), check=False, env=env)
    assert result.returncode != 0
    assert expected_error in result.stdout + result.stderr
    commands = mock_log.read_text(encoding="utf-8")
    assert "helm upgrade --install nexent " not in commands


def test_nexent_scope_requires_infrastructure_release(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
) -> None:
    project, env, mock_log = isolated_k8s_project
    result = _run(_deploy_command(project, "nexent"), check=False, env=env)
    assert result.returncode != 0
    assert "infrastructure release 'nexent-infrastructure' does not exist" in result.stdout
    assert "helm upgrade --install" not in mock_log.read_text(encoding="utf-8")


def test_legacy_single_release_is_rejected_before_helm_upgrade(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
) -> None:
    project, env, mock_log = isolated_k8s_project
    env.update({"MOCK_APP_EXISTS": "true", "MOCK_LEGACY_RELEASE": "true"})
    result = _run(_deploy_command(project), check=False, env=env)
    assert result.returncode != 0
    assert "Automatic migration from the legacy single release is not supported" in result.stdout
    assert "helm upgrade --install" not in mock_log.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("scope", "infra_exists", "expected_infra_upgrades", "expected_app_upgrades"),
    [
        ("infrastructure", "false", 1, 0),
        ("nexent", "true", 0, 2),
        ("all", "false", 1, 2),
    ],
)
def test_deploy_release_scopes(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
    scope: str,
    infra_exists: str,
    expected_infra_upgrades: int,
    expected_app_upgrades: int,
) -> None:
    project, env, mock_log = isolated_k8s_project
    env["MOCK_INFRA_EXISTS"] = infra_exists
    result = _run(_deploy_command(project, scope), check=False, env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    commands = mock_log.read_text(encoding="utf-8").splitlines()
    assert sum(
        line.startswith("helm upgrade --install nexent-infrastructure ") for line in commands
    ) == expected_infra_upgrades
    assert sum(line.startswith("helm upgrade --install nexent ") for line in commands) == expected_app_upgrades
    assert sum(line.startswith("kubectl cp ") for line in commands) == (1 if expected_app_upgrades else 0)


def test_uninstall_default_order_and_scopes(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
) -> None:
    project, env, mock_log = isolated_k8s_project
    uninstall = project / "deploy" / "k8s" / "uninstall.sh"
    result = _run(
        ["bash", str(uninstall), "--keep-namespace", "--keep-local-data"],
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    commands = mock_log.read_text(encoding="utf-8").splitlines()
    app_index = commands.index("helm uninstall nexent --namespace nexent")
    infra_index = commands.index("helm uninstall nexent-infrastructure --namespace nexent")
    assert app_index < infra_index


def test_uninstall_nexent_scope_leaves_infrastructure_release(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
) -> None:
    project, env, mock_log = isolated_k8s_project
    result = _run(
        [
            "bash",
            str(project / "deploy" / "k8s" / "uninstall.sh"),
            "--release-scope",
            "nexent",
            "--keep-namespace",
            "--keep-local-data",
        ],
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    commands = mock_log.read_text(encoding="utf-8")
    assert "helm uninstall nexent --namespace nexent" in commands
    assert "helm uninstall nexent-infrastructure" not in commands


def test_uninstall_infrastructure_scope_has_dependency_guard(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
) -> None:
    project, env, mock_log = isolated_k8s_project
    env["MOCK_APP_EXISTS"] = "true"
    result = _run(
        [
            "bash",
            str(project / "deploy" / "k8s" / "uninstall.sh"),
            "--release-scope",
            "infrastructure",
            "--keep-namespace",
            "--keep-local-data",
        ],
        check=False,
        env=env,
    )
    assert result.returncode != 0
    assert "cannot uninstall 'nexent-infrastructure'" in result.stdout
    assert "helm uninstall" not in mock_log.read_text(encoding="utf-8")


@pytest.mark.parametrize("persistence_mode", ["dynamic", "existing"])
def test_uninstall_non_local_mode_skips_local_data_prompt_in_tty(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
    persistence_mode: str,
) -> None:
    project, env, _ = isolated_k8s_project
    (project / "deploy" / "k8s" / "deploy.options").write_text(
        f'k8s:\n  persistenceMode: "{persistence_mode}"\n',
        encoding="utf-8",
    )
    env["DEPLOYMENT_LANG"] = "en"

    result = _run_in_pseudo_tty(
        [
            "bash",
            str(project / "deploy" / "k8s" / "uninstall.sh"),
            "--keep-namespace",
        ],
        env=env,
        input_text="n\n",
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"Persistence mode is '{persistence_mode}'; skipping local PV directory cleanup." in result.stdout
    assert "Delete local PV data under" not in result.stdout
    assert "Deleting local PV data" not in result.stdout


@pytest.mark.parametrize("persistence_mode", ["dynamic", "existing"])
@pytest.mark.parametrize(
    "arguments",
    [
        ["--delete-local-data", "true", "--keep-namespace"],
        ["delete-all", "--keep-namespace"],
    ],
    ids=["explicit-delete", "delete-all"],
)
def test_uninstall_non_local_mode_ignores_local_data_deletion(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
    persistence_mode: str,
    arguments: list[str],
) -> None:
    project, env, _ = isolated_k8s_project
    (project / "deploy" / "k8s" / "deploy.options").write_text(
        f"k8s:\n  persistenceMode: {persistence_mode}\n",
        encoding="utf-8",
    )
    env["DEPLOYMENT_LANG"] = "en"

    result = _run(
        ["bash", str(project / "deploy" / "k8s" / "uninstall.sh"), *arguments],
        check=False,
        env=env,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"Persistence mode is '{persistence_mode}'; skipping local PV directory cleanup." in result.stdout
    assert "Deleting local PV data" not in result.stdout


def test_uninstall_reads_legacy_persistence_mode(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
) -> None:
    project, env, _ = isolated_k8s_project
    (project / "deploy" / "k8s" / "deploy.options").write_text(
        "PERSISTENCE_MODE='dynamic'\n",
        encoding="utf-8",
    )
    env["DEPLOYMENT_LANG"] = "en"

    result = _run(
        [
            "bash",
            str(project / "deploy" / "k8s" / "uninstall.sh"),
            "--delete-local-data",
            "true",
            "--keep-namespace",
        ],
        check=False,
        env=env,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Persistence mode is 'dynamic'; skipping local PV directory cleanup." in result.stdout
    assert "Deleting local PV data" not in result.stdout


def test_uninstall_non_local_mode_still_validates_local_data_option(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
) -> None:
    project, env, _ = isolated_k8s_project
    (project / "deploy" / "k8s" / "deploy.options").write_text(
        "k8s:\n  persistenceMode: dynamic\n",
        encoding="utf-8",
    )
    env["DEPLOYMENT_LANG"] = "en"

    result = _run(
        [
            "bash",
            str(project / "deploy" / "k8s" / "uninstall.sh"),
            "--delete-local-data",
            "invalid",
            "--keep-namespace",
        ],
        check=False,
        env=env,
    )

    assert result.returncode != 0
    assert "Invalid boolean value: invalid." in result.stdout


def test_uninstall_local_mode_keeps_prompt_and_explicit_options(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
) -> None:
    project, env, _ = isolated_k8s_project
    (project / "deploy" / "k8s" / "deploy.options").write_text(
        "k8s:\n  persistenceMode: local\n",
        encoding="utf-8",
    )
    env["DEPLOYMENT_LANG"] = "en"

    prompted = _run_in_pseudo_tty(
        [
            "bash",
            str(project / "deploy" / "k8s" / "uninstall.sh"),
            "--keep-namespace",
        ],
        env=env,
        input_text="n\n",
    )
    kept = _run(
        [
            "bash",
            str(project / "deploy" / "k8s" / "uninstall.sh"),
            "--keep-local-data",
            "--keep-namespace",
        ],
        check=False,
        env=env,
    )

    safe_bin = project / "safe-bin"
    safe_bin.mkdir()
    _write_executable(safe_bin / "rm", "#!/bin/bash\nexit 0\n")
    delete_env = env.copy()
    delete_env["PATH"] = f"{safe_bin}:{delete_env['PATH']}"
    deleted = _run(
        [
            "bash",
            str(project / "deploy" / "k8s" / "uninstall.sh"),
            "--delete-local-data",
            "true",
            "--keep-namespace",
        ],
        check=False,
        env=delete_env,
    )

    assert prompted.returncode == 0, prompted.stdout + prompted.stderr
    assert "Delete local PV data under" in prompted.stdout
    assert "Local PV data preserved." in prompted.stdout
    assert kept.returncode == 0, kept.stdout + kept.stderr
    assert "Local PV data preserved." in kept.stdout
    assert deleted.returncode == 0, deleted.stdout + deleted.stderr
    assert "Deleting local PV data..." in deleted.stdout


@pytest.mark.parametrize(
    "deploy_options",
    [
        None,
        "not: [valid\n",
        "k8s:\n  persistenceMode: unsupported\n",
    ],
    ids=["missing", "damaged", "unknown"],
)
def test_uninstall_unknown_persistence_mode_keeps_compatible_prompt(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
    deploy_options: str | None,
) -> None:
    project, env, _ = isolated_k8s_project
    if deploy_options is not None:
        (project / "deploy" / "k8s" / "deploy.options").write_text(deploy_options, encoding="utf-8")
    env["DEPLOYMENT_LANG"] = "en"

    result = _run_in_pseudo_tty(
        [
            "bash",
            str(project / "deploy" / "k8s" / "uninstall.sh"),
            "--keep-namespace",
        ],
        env=env,
        input_text="n\n",
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Delete local PV data under" in result.stdout
    assert "Local PV data preserved." in result.stdout


def test_uninstall_missing_persistence_mode_non_interactive_preserves_local_data(
    isolated_k8s_project: tuple[Path, dict[str, str], Path],
) -> None:
    project, env, _ = isolated_k8s_project
    env["DEPLOYMENT_LANG"] = "en"

    result = _run(
        [
            "bash",
            str(project / "deploy" / "k8s" / "uninstall.sh"),
            "--keep-namespace",
        ],
        check=False,
        env=env,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Delete local PV data under" not in result.stdout
    assert "Local PV data preserved." in result.stdout
