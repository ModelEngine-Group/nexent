# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Docker rollback checks against simulated releases with different HTTP contracts."""

import importlib
from pathlib import Path

import pytest


@pytest.fixture()
def docker(monkeypatch, mocker):
    root = Path(__file__).resolve().parents[3] / "deploy"
    monkeypatch.syspath_prepend(str(root / "common"))
    monkeypatch.syspath_prepend(str(root / "docker"))
    adapter = importlib.import_module("rollback_docker")
    active = {name: {"Image": name, "State": {"Running": True}}
              for name in ("nexent-config", "nexent-runtime")}
    mocker.patch.object(adapter, "containers", return_value=active)
    mocker.patch.object(adapter, "run", return_value="200")
    clock = mocker.patch.object(adapter, "time")
    clock.monotonic.side_effect = [0, 301]
    return adapter


def plan(version):
    services = {name: {"id": name} for name in ("nexent-config", "nexent-runtime")}
    return {"compose": ["docker", "compose"], "env": {},
            "meta": {"services": services, "version": version, "cluster": "200"}}


@pytest.mark.parametrize(("version", "path"), [
    ("v2.4.0", "/docs"), ("2.5.1", "/docs"), ("v2.6.0", "/health/ready"),
    ("v2.9.2", "/health/ready"), ("v2.10.0", "/health/ready"), ("custom", "/health/ready"),
])
def test_start_and_verify_probe_the_restored_release(docker, version, path):
    restored = plan(version)
    docker.start(restored)
    docker.verify(restored)
    probes = [(call.args[2], call.args[-1]) for call in docker.run.call_args_list if "curl" in call.args]
    assert probes == [
        ("nexent-config", f"http://127.0.0.1:5010{path}"),
        ("nexent-runtime", f"http://127.0.0.1:5014{path}"),
    ] * 2


def test_renamed_management_is_checked_on_rollback(docker):
    services = {"nexent-management": {"id": "management-id"}}
    active = {"nexent-management": {"Image": "management-id", "State": {"Running": True}}}
    docker.check_services(services, {"services": services, "version": "v2.9.2"}, active)
    assert docker.run.call_args.args[2] == "nexent-management"
    assert docker.run.call_args.args[-1] == "http://127.0.0.1:5010/health/ready"


@pytest.mark.parametrize(("version", "status", "path"), [
    ("v2.4.0", "404", "/docs"), ("v2.5.0", "302", "/docs"),
    ("v2.6.0", "404", "/health/ready"), ("v2.9.2", "503", "/health/ready"),
    ("v2.4.0", RuntimeError("docker exec failed"), "/docs"),
])
def test_failed_probe_stops_rollback_and_identifies_service(docker, version, status, path):
    docker.run.side_effect = ["", "200", status]
    with pytest.raises(RuntimeError, match=f"Timed out.*nexent-runtime.*{path}") as error:
        docker.start(plan(version))
    if isinstance(status, str):
        assert status in str(error.value)
    assert docker.run.call_count == 3


@pytest.mark.parametrize("fault", ["missing", "image", "health"])
def test_container_checks_gate_application_probes(docker, fault):
    containers = docker.containers.return_value
    if fault == "missing":
        del containers["nexent-config"]
    elif fault == "image":
        containers["nexent-config"]["Image"] = "different"
    else:
        containers["nexent-config"]["State"]["Health"] = {"Status": "unhealthy"}
    with pytest.raises(RuntimeError, match="Timed out.*nexent-config"):
        docker.start(plan("v2.4.0"))
    assert docker.run.call_count == 1
