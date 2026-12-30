# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared Config pods must avoid shadowing Python standard-library modules."""

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml


@pytest.mark.parametrize("paused", [False, True])
def test_config_chart_launches_the_package_module(paused):
    helm = shutil.which("helm")
    assert helm, "Helm is required for backend launcher template verification"
    root = Path(__file__).resolve().parents[3]
    result = subprocess.run(
        [helm, "template", "launcher-test", str(root / "deploy/k8s/helm/nexent"),
         "--set", f"global.businessPaused={str(paused).lower()}",
         "--set", "global.sandboxProvider=docker",
         "--set", "nexent-runtime.replicaCount=1",
         "--set", "nexent-common.secrets.jwtSecret=isolated-launcher-fixture"],
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    documents = [doc for doc in yaml.safe_load_all(result.stdout) if isinstance(doc, dict)]
    deployment = next(doc for doc in documents if doc.get("kind") == "Deployment"
                      and doc["metadata"]["name"] == "nexent-config")
    config = next(container for container in deployment["spec"]["template"]["spec"]["containers"]
                  if container["name"] == "nexent-management")
    assert config["command"] == [
        "/opt/nexent/scripts/start-backend.sh", "python", "-m", "management.launcher",
    ]
    assert {"name": "NEXENT_SQL_STARTUP_MODE", "value": "wait"} in config["env"]
    jobs = [doc for doc in documents if doc.get("kind") == "Job"
            and "-system-bootstrap-" in doc["metadata"]["name"]]
    assert bool(jobs) is paused
    migration_jobs = [doc for doc in documents if doc.get("kind") == "Job"
                      and doc["metadata"]["labels"].get("app") == "nexent-sql-migrate"]
    assert bool(migration_jobs) is not paused
    if not paused:
        migrator = migration_jobs[0]["spec"]["template"]["spec"]["containers"][0]
        assert migrator["command"] == ["/opt/nexent/scripts/start-backend.sh", "true"]
        assert migrator["envFrom"] == [
            {"configMapRef": {"name": "nexent-config"}},
            {"secretRef": {"name": "nexent-env"}},
            {"secretRef": {"name": "nexent-monitoring-env"}},
            {"secretRef": {"name": "nexent-secrets"}},
        ]
        assert {"name": "NEXENT_SQL_STARTUP_MODE", "value": "migrate"} in migrator["env"]
        assert {"name": "NEXENT_SQL_SKIP_IF_CURRENT", "value": "true"} in migrator["env"]
    if paused:
        bootstrap = jobs[0]["spec"]["template"]["spec"]["containers"][0]
        assert {"name": "NEXENT_SQL_STARTUP_MODE", "value": "migrate"} in bootstrap["env"]
        assert {"name": "NEXENT_SQL_SKIP_IF_CURRENT", "value": "true"} in bootstrap["env"]
        assert bootstrap["command"][:2] == ["sh", "-c"]
        assert "python -m management.services.agent.system.initialize" in bootstrap["command"][2]
        assert "python -m management.services.agent.system.release" in bootstrap["command"][2]


@pytest.mark.parametrize("suffix", [".yml", ".prod.yml"])
def test_docker_services_only_check_the_migration_state(suffix):
    root = Path(__file__).resolve().parents[3]
    compose = root / f"deploy/docker/compose/docker-compose{suffix}"
    services = yaml.safe_load(compose.read_text(encoding="utf-8"))["services"]
    assert "nexent-sql-migrate" not in services
    assert "nexent-config" not in services and "nexent-data-process" not in services
    assert "nexent-config" in services["nexent-management"]["networks"]["nexent"]["aliases"]
    for name in ("nexent-management", "nexent-runtime"):
        assert services[name]["entrypoint"][0] == "/opt/nexent/scripts/start-backend.sh"
        assert services[name]["environment"]["NEXENT_SQL_STARTUP_MODE"] == "wait"
