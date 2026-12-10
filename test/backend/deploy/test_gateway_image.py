# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Gateway deployment boundaries and the executable image-selection contract."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[3]
CHART = ROOT / "deploy/k8s/helm/nexent"


def dockerfile_instructions(image):
    source = (ROOT / "deploy/images/dockerfiles" / image / "Dockerfile").read_text(encoding="utf-8")
    return {line.strip().split(maxsplit=1)[0].upper() for line in source.splitlines()
            if line.strip() and not line.lstrip().startswith("#")}


def test_gateway_image_delegates_the_application_command_like_main():
    for image in ("gateway", "main"):
        assert {"ENTRYPOINT", "CMD"}.isdisjoint(dockerfile_instructions(image))


def test_gateway_image_inherits_the_base_image_user():
    assert "USER" not in dockerfile_instructions("gateway")


def bash_run(script):
    # Windows' system bash may launch WSL; these scripts also support Git Bash.
    git_bash = Path("C:/Program Files/Git/bin/bash.exe")
    executable = str(git_bash) if os.name == "nt" and git_bash.exists() else shutil.which("bash")
    assert executable, "Bash is required for deployment verification"
    result = subprocess.run([executable, "-c", script], cwd=ROOT, capture_output=True,
                            text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


@pytest.mark.parametrize("selection", ["--gateway", "--images gateway", "--all", "--components application"])
def test_gateway_build_selection(selection):
    result = bash_run(f"bash deploy/images/build.sh {selection} --version gateway-fixture --dry-run")
    assert "nexent/nexent-gateway:gateway-fixture" in result
    assert "gateway/Dockerfile" in result


@pytest.mark.parametrize("source,prefix", [
    ("general", "nexent"),
    ("mainland", "ccr.ccs.tencentyun.com/nexent-hub"),
])
def test_gateway_image_source_files(source, prefix):
    result = bash_run(f'APP_VERSION=fixture; source deploy/env/image-source.{source}.env; printf "%s" "$NEXENT_GATEWAY_IMAGE"')
    assert result == f"{prefix}/nexent-gateway:fixture"


@pytest.mark.parametrize("mode,expected", [
    ("general", "nexent/nexent-gateway:fixture"),
    ("local-latest", "nexent/nexent-gateway:latest"),
])
def test_gateway_image_defaults_and_helm_override(mode, expected):
    result = bash_run(f'''source deploy/common/common.sh
DEPLOYMENT_APP_VERSION=fixture
DEPLOYMENT_IMAGE_SOURCE={mode}
DEPLOYMENT_IMAGE_REGISTRY_PREFIX=
DEPLOYMENT_SANDBOX_MODE=disabled
deployment_apply_image_source
printf '%s\\n' "$NEXENT_GATEWAY_IMAGE"
deployment_render_image_rollout_checksums
deployment_render_image_values
''')
    assert result.splitlines()[0] == expected
    assert "gatewayImage:" in result
    overrides = yaml.safe_load(result[result.index("nexent-config:"):])
    image = overrides["nexent-gateway"]["images"]["backend"]
    assert image["repository"] + ":" + image["tag"] == expected


@pytest.mark.parametrize("filename", ["docker-compose.yml", "docker-compose.prod.yml"])
def test_compose_gateway_has_no_business_dependencies(filename):
    compose = yaml.safe_load((ROOT / "deploy/docker/compose" / filename).read_text(encoding="utf-8"))
    gateway = compose["services"]["nexent-gateway"]
    assert "NEXENT_GATEWAY_IMAGE" in gateway["image"]
    assert gateway["entrypoint"] == ["python", "-m", "backend.http.gateway_service"]
    assert gateway["environment"]["GATEWAY_PORT"] == "5013"
    assert "nexent-northbound" not in compose["services"]
    assert "NEXENT_POSTGRES_PASSWORD" in gateway["environment"]
    assert gateway["environment"]["GATEWAY_AUTH_ENABLED"] == "true"
    assert "JWT_ISSUER" in gateway["environment"]
    assert "JWT_SECRET" in gateway["environment"]
    assert gateway["environment"].get("GATEWAY_LOG_DIR") == "/mnt/nexent-data/logs/gateway"
    assert gateway["environment"].get("LOG_ROTATION_INTERVAL") == "${LOG_ROTATION_INTERVAL:-1}"
    assert gateway["environment"].get("LOG_MAX_BYTES") == "${LOG_MAX_BYTES:-52428800}"
    assert gateway["environment"].get("LOG_BACKUP_COUNT") == "${LOG_BACKUP_COUNT:-30}"
    assert gateway["volumes"] == ["${ROOT_DIR}/logs:/mnt/nexent-data/logs"]
    assert not {"env_file", "user", "command"} & gateway.keys()
    assert set(gateway["depends_on"]) == {"nexent-runtime"}
    assert gateway["healthcheck"]["test"] == ["CMD", "python", "-m", "gateway.healthcheck"]
    mcp = compose["services"]["nexent-mcp"]
    assert mcp["environment"]["GATEWAY_AUTH_ENABLED"] == "true"
    assert mcp["environment"]["GATEWAY_SERVICE_URL"] == "http://nexent-gateway:5013"


@pytest.mark.parametrize("public_origin", ["", "https://portal.example.test:8443"], ids=["default", "custom-origin"])
def test_helm_gateway_is_independent_and_scalable(tmp_path, public_origin):
    helm = shutil.which("helm")
    assert helm, "Helm is required for deployment verification"
    # Build file:// dependencies in a temporary copy, without cluster access.
    chart = tmp_path / "charts/nexent-gateway"
    shutil.copytree(CHART / "charts/nexent-gateway", chart)
    shutil.copytree(CHART / "charts/nexent-common", chart.parent / "nexent-common")
    dependencies = subprocess.run([helm, "dependency", "build", str(chart), "--skip-refresh",
                                   "--repository-config", str(tmp_path / "repositories.yaml"),
                                   "--repository-cache", str(tmp_path / "helm-cache")],
                                  capture_output=True, text=True, timeout=30)
    assert dependencies.returncode == 0, dependencies.stderr
    values = tmp_path / "global.yaml"
    global_values = {"namespace": "nexent", "deploymentVersion": "full"}
    if public_origin:
        global_values["webPublicOrigin"] = public_origin
    values.write_text(yaml.safe_dump({"global": global_values}), encoding="utf-8")
    result = subprocess.run([helm, "template", "gateway", str(chart),
                             "-f", str(values), "--set", "replicaCount=2",
                             "--set", "nexent-common.secrets.jwtSecret=deployment-test-fixture"],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    documents = [item for item in yaml.safe_load_all(result.stdout) if item]
    config = next(item for item in documents if item.get("kind") == "ConfigMap" and item["metadata"]["name"] == "nexent-config")
    assert "GATEWAY_AUTH_ENABLED" not in config["metadata"]
    assert config["data"]["GATEWAY_AUTH_ENABLED"] == "true"
    assert config["data"]["GATEWAY_SERVICE_URL"] == "http://nexent-gateway:5013"
    deployment = next(item for item in documents if item.get("kind") == "Deployment")
    assert deployment["spec"]["replicas"] == 2
    assert deployment["spec"]["strategy"]["type"] == "RollingUpdate"
    pod = deployment["spec"]["template"]["spec"]
    container = pod["containers"][0]
    assert container["image"] == "nexent/nexent-gateway:latest"
    assert container["command"] == ["python", "-m", "backend.http.gateway_service"]
    security = container["securityContext"]
    assert {"runAsNonRoot", "runAsUser"}.isdisjoint(security)
    assert security["allowPrivilegeEscalation"] is False
    assert security["capabilities"]["drop"] == ["ALL"]
    assert not {"envFrom", "volumeMounts"} & container.keys()
    assert "volumes" not in pod
    env = {item["name"]: item for item in container["env"]}
    assert env["JWT_SECRET"]["valueFrom"]["secretKeyRef"]["key"] == "JWT_SECRET"
    assert env["GATEWAY_SIGNING_SECRET"]["valueFrom"]["secretKeyRef"]["optional"] is True
    assert set(env) == {"TZ", "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB", "POSTGRES_USER", "NEXENT_POSTGRES_PASSWORD", "JWT_SECRET", "JWT_ISSUER", "GATEWAY_SIGNING_SECRET", "GATEWAY_AUTH_ENABLED",
                        "GATEWAY_MANAGEMENT_URL", "GATEWAY_NORTHBOUND_URL", "GATEWAY_RUNTIME_URL", "GATEWAY_OPS_URL", "DEPLOYMENT_VERSION", "GATEWAY_PORT",
                        "GATEWAY_NB_EXCLUDED_CAPABILITIES", "NEXENT_HTTPS_MODE", "NEXENT_AUTH_COOKIE_SECURE",
                        "NEXENT_WEB_PUBLIC_ORIGIN", "NEXT_PUBLIC_BASE_PATH"}
    assert env["NEXENT_HTTPS_MODE"]["value"] == "disabled"
    assert env["NEXENT_AUTH_COOKIE_SECURE"]["value"] == "false"
    assert env["NEXENT_WEB_PUBLIC_ORIGIN"]["value"] == public_origin
    assert env["NEXT_PUBLIC_BASE_PATH"]["value"] == ""
    # The emergency kill switch defaults to empty (expose all declared rows).
    assert env["GATEWAY_NB_EXCLUDED_CAPABILITIES"]["value"] == ""


def test_offline_application_includes_gateway():
    result = bash_run("bash deploy/offline/build_offline_package.sh --defaults --target docker "
                      "--version gateway-fixture --components application --image-source general "
                      "--include-sandbox false --dry-run")
    assert "nexent/nexent-gateway:gateway-fixture" in result
    assert "nexent/nexent-management:gateway-fixture" in result
    assert "nexent/nexent:gateway-fixture" not in result


def test_custom_gateway_image_uses_registry_prefix():
    result = bash_run('''source deploy/common/common.sh
DEPLOYMENT_IMAGE_SOURCE=general
DEPLOYMENT_SANDBOX_MODE=disabled
DEPLOYMENT_IMAGE_REGISTRY_PREFIX=mirror.example.test/team
NEXENT_GATEWAY_IMAGE=example/gateway:fixed
deployment_apply_image_source
printf '%s' "$NEXENT_GATEWAY_IMAGE"
''')
    assert result == "mirror.example.test/team/example/gateway:fixed"


@pytest.mark.parametrize("registry", ["overseas", "mainland"])
def test_release_matrix_publishes_gateway_and_service_images(registry):
    workflow = yaml.safe_load((ROOT / f".github/workflows/docker-build-push-{registry}.yml").read_text(encoding="utf-8"))
    images = workflow["jobs"]["build-and-push"]["strategy"]["matrix"]["image"]
    assert {"gateway", "management", "runtime", "ops", "mcp"}.issubset(images)
    assert "main" not in images
    assert "mcp-service" not in images
