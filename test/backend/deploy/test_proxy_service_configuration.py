# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Regression tests for Web, Gateway, and indexing deployment configuration."""

import os
import shutil
import subprocess

import pytest
import yaml

from .test_workbench_publication import BASH, REPO, shell_function

GATEWAY_URL = "http://nexent-gateway:5013/api"
LEGACY_INDEX_URL = "http://nexent-config:5010/api"
REMOTE_URL = "https://remote.example.test/prefix/api"


def run_bash(script, env):
    result = subprocess.run(
        [BASH, "-c", script],
        cwd=REPO,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
    )
    assert result.returncode == 0, result.stderr


def render_k8s_runtime_values(tmp_path, env):
    generated_values = tmp_path / "runtime-values.yaml"
    script = "\n".join(
        shell_function("k8s", name)
        for name in (
            "yaml_quote",
            "env_or_default",
            "render_yaml_literal_file",
            "render_k8s_runtime_config_values",
        )
    )
    script += '''
DEPLOY_ROOT="$PWD/deploy"
SQL_INIT_FILE="$DEPLOY_ROOT/sql/init.sql"
render_k8s_runtime_config_values "$FIXTURE_VALUES"
'''
    run_bash(script, {**env, "FIXTURE_VALUES": generated_values.as_posix()})
    return generated_values


def test_k8s_does_not_render_a_separate_web_northbound_upstream(tmp_path):
    generated_values = render_k8s_runtime_values(tmp_path, {"NORTHBOUND_API_SERVER": REMOTE_URL})
    config = yaml.safe_load(generated_values.read_text(encoding="utf-8"))["nexent-common"]["config"]
    assert "northboundServer" not in config.get("services", {})


def render_entrypoint_containers(*args):
    helm = shutil.which("helm")
    if not helm:
        pytest.skip("Helm is required to render the Web and Gateway Deployments")
    result = subprocess.run(
        [
            helm, "template", "nexent", "deploy/k8s/helm/nexent",
            "--set", "global.sandboxNetworkPolicyVerified=true", *args,
            "--set-string", "nexent-common.secrets.jwtSecret=test-only",
        ],
        cwd=REPO,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    deployments = [
        doc for doc in yaml.safe_load_all(result.stdout)
        if doc and doc["kind"] == "Deployment" and doc["metadata"]["name"] in {"nexent-gateway", "nexent-web"}
    ]
    assert sorted(doc["metadata"]["name"] for doc in deployments) == ["nexent-gateway", "nexent-web"]
    return {
        doc["metadata"]["name"]: doc["spec"]["template"]["spec"]["containers"][0]
        for doc in deployments
    }


@pytest.mark.parametrize(
    "cookie_setting,share_url,public_share_url,expected_cookie",
    [
        (None, None, None, "true"),
        ("", "", "https://public.example.test/nexent", "true"),
        ("true", "https://share.example.test/nexent", "", "true"),
        ("false", "https://share.example.test/nexent", "https://public.example.test/nexent", "false"),
    ],
)
def test_k8s_routes_cookie_and_share_settings_to_their_consumers(
    tmp_path, monkeypatch, cookie_setting, share_url, public_share_url, expected_cookie,
):
    for name, value in {
        "NEXENT_AUTH_COOKIE_SECURE": cookie_setting,
        "SHARE_BASE_URL": share_url,
        "NEXT_PUBLIC_SHARE_BASE_URL": public_share_url,
    }.items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)

    generated_values = render_k8s_runtime_values(tmp_path, {})
    containers = render_entrypoint_containers("-f", str(generated_values))
    gateway_env = {entry["name"]: entry.get("value") for entry in containers["nexent-gateway"]["env"]}
    assert gateway_env["NEXENT_AUTH_COOKIE_SECURE"] == expected_cookie

    web = containers["nexent-web"]
    web_env = {entry["name"]: entry for entry in web["env"]}
    assert "NEXENT_AUTH_COOKIE_SECURE" not in web_env
    assert web_env["SHARE_BASE_URL"]["value"] == (share_url or "")
    assert web_env["NEXT_PUBLIC_SHARE_BASE_URL"]["value"] == (public_share_url or "")
    assert all("secretRef" not in source for source in web.get("envFrom", []))
    secret_refs = {
        name: entry["valueFrom"]["secretKeyRef"] for name, entry in web_env.items()
        if "secretKeyRef" in entry.get("valueFrom", {})
    }
    assert secret_refs == {
        name: {"name": "nexent-env", "key": name, "optional": True}
        for name in ("LOG_ROTATION_INTERVAL", "LOG_MAX_BYTES", "LOG_BACKUP_COUNT")
    }


@pytest.mark.parametrize("mode,setting,expected_cookie", [
    ("disabled", None, "true"), ("disabled", "", "true"), ("disabled", "true", "true"),
    ("disabled", "false", "false"), ("custom", "false", "true"),
])
def test_direct_helm_web_cookie_setting_reaches_gateway_and_requires_secure_tls(mode, setting, expected_cookie):
    cookie_override = [] if setting is None else ["--set", f"nexent-web.config.authCookieSecure={setting}"]
    containers = render_entrypoint_containers(
        *cookie_override,
        "--set", f"global.webHttpsMode={mode}",
        "--set-string", "global.webBasePath=/team/web",
        "--set-string", "nexent-web.tls.cert=test-cert,nexent-web.tls.key=test-key",
    )
    environments = {
        name: {entry["name"]: entry.get("value") for entry in container["env"]}
        for name, container in containers.items()
    }
    for env in environments.values():
        assert env["NEXT_PUBLIC_BASE_PATH"] == "/team/web"
        assert env["NEXENT_HTTPS_MODE"] == mode
    assert environments["nexent-gateway"]["NEXENT_AUTH_COOKIE_SECURE"] == expected_cookie


@pytest.mark.parametrize("filename", ["docker-compose.yml", "docker-compose.prod.yml"])
def test_compose_worker_reads_index_endpoint_from_the_env_file(filename):
    compose_file = REPO / "deploy" / "docker" / "compose" / filename
    worker = yaml.safe_load(compose_file.read_text(encoding="utf-8"))["services"]["nexent-data-process"]
    assert "ELASTICSEARCH_SERVICE" not in worker["environment"]
    assert "../../env/.env" in worker["env_file"]
    assert "nexent-gateway" not in worker["depends_on"]


@pytest.mark.parametrize(
    "components,configured,expected",
    [
        ("infrastructure,application,data-process", LEGACY_INDEX_URL, GATEWAY_URL),
        ("application,data-process", REMOTE_URL, REMOTE_URL),
        ("data-process", REMOTE_URL, REMOTE_URL),
        ("data-process", LEGACY_INDEX_URL, LEGACY_INDEX_URL),
    ],
)
def test_docker_upgrade_only_migrates_the_old_full_stack_default(tmp_path, components, configured, expected):
    env_file = tmp_path / ".env"
    env_file.write_text(f'ELASTICSEARCH_SERVICE="{configured}"\nUNCHANGED=1\n', encoding="utf-8")
    script = 'source deploy/common/common.sh\n' + shell_function("docker", "migrate_legacy_index_gateway")
    script += '''
ROOT_ENV_FILE="$FIXTURE_ENV_FILE"
DEPLOYMENT_COMPONENTS="$FIXTURE_COMPONENTS"
migrate_legacy_index_gateway && migrate_legacy_index_gateway
'''
    run_bash(script, {"FIXTURE_ENV_FILE": env_file.as_posix(), "FIXTURE_COMPONENTS": components})
    assert env_file.read_text(encoding="utf-8") == f'ELASTICSEARCH_SERVICE="{expected}"\nUNCHANGED=1\n'
