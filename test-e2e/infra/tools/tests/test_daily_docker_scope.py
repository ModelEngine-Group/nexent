# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Regression tests for Docker Daily scope, routing and Web readiness."""

import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import httpx
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "test-e2e/infra/tools"))
import daily_docker
import suite
from suite_runtime import finalize


def test_docker_plan_is_a_partition_and_keeps_offline_and_mixed_checks():
    records = [{"case_id": path.parent.name} for path in (ROOT / "test-e2e/cases").glob("*/case.yaml")]
    plan, scope = daily_docker.docker_plan(ROOT, records)
    active = {row["case_id"] for row in plan}
    isolated = {"WEB-STATIC-ENTRY-D3-001", "DEPLOY-WEB-STATIC-D5-001"}
    assert isolated <= set(scope["isolated_lab"])
    excluded = set(scope["kubernetes_only"]) | set(scope["isolated_lab"])
    assert not active & excluded
    assert scope["registry_count"] == len(plan) + scope["excluded_count"] == len(records)
    assert {"KSM-EXECUTION-D3-001", "KSM-DOWNLOAD-D4-001", "SBL-JIUWEN-K8S-D3-001",
            "RUNTIME-SCHEDULER-D3-001", "RUNTIME-ADMISSION-D2-001", "DEPLOY-WEB-K8S-D5-001"} <= excluded
    assert {"OPS-BOOTSTRAP-D1-001", "DEPLOY-WEB-IMAGE-D5-001", "WEB-STATIC-SMOKE-D3-001", "DEPLOY-UPGRADE-D5-001",
            "NSC-PROXY-D5-001", "RUNTIME-CAPACITY-D3-001"} <= active
    for cid in active:
        script = ROOT / "test-e2e/cases" / cid / "test.py"
        if script.is_file():
            text = script.read_text(encoding="utf-8")
            assert "from shared.runtime_scaling_k8s import" not in text, cid
            assert "from shared.ksm_kubernetes import" not in text, cid


@pytest.mark.parametrize("values", [["K", "K"], ["unknown"], ["K", "D"], {"K": 1}])
def test_bad_exclusions_do_not_silently_shrink_the_plan(tmp_path, values):
    config = tmp_path / "test-e2e/infra/config/docker-daily-exclusions.yaml"
    config.parent.mkdir(parents=True)
    config.write_text(yaml.safe_dump({"kubernetes_only": values, "isolated_lab": []}), encoding="utf-8")
    with pytest.raises(ValueError):
        daily_docker.docker_plan(tmp_path, [{"case_id": "D"}, {"case_id": "K"}])


def test_case_cannot_be_excluded_twice(tmp_path):
    path = tmp_path / "test-e2e/infra/config/docker-daily-exclusions.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("kubernetes_only: [K]\nisolated_lab: [K]", encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate"):
        daily_docker.docker_plan(tmp_path, [{"case_id": "K"}, {"case_id": "D"}])


def test_excluded_cases_do_not_turn_into_not_executed(tmp_path):
    scope = {"registry_count": 3, "environment": "docker", "excluded_count": 2, "kubernetes_only": ["K"], "isolated_lab": ["L"]}
    (tmp_path / "asset-validation.json").write_text(json.dumps({
        "status": "VALID", "blocked_cases": [], "issues": [], "execution_scope": scope,
    }), encoding="utf-8")
    row = {"case_id": "D", "stage": "D1", "result": "PASS"}
    summary = finalize(tmp_path, [row], [row.copy()])
    assert summary["execution_complete"] and summary["planned"] == 1
    assert summary["execution_scope"] == scope
    assert summary["counts"] == {"PASS": 1}
    assert "1 Kubernetes-only, 1 isolated lab" in (tmp_path / "report.md").read_text(encoding="utf-8")


def test_web_reload_requires_valid_config_and_real_json(monkeypatch):
    run = Mock()
    monkeypatch.setattr(daily_docker.subprocess, "run", run)
    monkeypatch.setattr(daily_docker.time, "sleep", lambda _: None)
    probe = Mock(side_effect=[Mock(status_code=502), Mock(status_code=200, json=lambda: {}),
                              Mock(status_code=200, json=lambda: {"deployment_version": "local"})])
    monkeypatch.setattr(httpx, "get", probe)
    result = daily_docker.refresh_web({"NEXENT_BASE_URL": "http://web/"})
    assert result == {"status": "PASS", "attempts": 3}
    assert [call.args[0][4:] for call in run.call_args_list] == [["-t"], ["-s", "reload"]]
    assert probe.call_args.args[0] == "http://web/api/tenant_config/deployment_version"
    run.reset_mock()
    run.side_effect = subprocess.CalledProcessError(1, ["nginx", "-t"])
    assert daily_docker.refresh_web({})["status"] == "FAIL"
    assert run.call_count == 1


def test_web_failure_leaves_diagnostics_without_stopping_other_stages(tmp_path, monkeypatch):
    hooks = {"deploy": [["bash", "{repo}/deploy/docker/deploy.sh"]], "preflight": [["check"]]}
    monkeypatch.setattr(suite, "logged", lambda *args: 0)
    monkeypatch.setattr(daily_docker.subprocess, "run", Mock())
    monkeypatch.setattr(daily_docker.time, "sleep", lambda _: None)
    probe = Mock(return_value=Mock(status_code=502))
    monkeypatch.setattr(httpx, "get", probe)
    suite.execute_hooks("preflight", {"hooks": hooks, "command_timeout_seconds": 1},
                        ROOT, tmp_path, tmp_path, {"NEXENT_BASE_URL": "http://web"})
    assert probe.call_count == 5
    assert json.loads((tmp_path / "d0/web-gateway.json").read_text())["http_status"] == 502
