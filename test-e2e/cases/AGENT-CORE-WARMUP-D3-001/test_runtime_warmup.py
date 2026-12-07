# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Check the Runtime readiness boundary in a fresh server process for each core."""

import json
import os
import socket
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[3]
ADAPTER = "nexent.core.agents.cores.jiuwen.adapter"
SMOL_ADAPTER = "nexent.core.agents.cores.smolagents.adapter"
HARNESS = "openjiuwen.harness.factory"
NATIVE_DEPS = "nexent.core.agents.cores.jiuwen.native_dependencies"
pytestmark = [pytest.mark.case_id("AGENT-CORE-WARMUP-D3-001"), pytest.mark.stage("D3")]


def _serve(evidence_path):
    import uvicorn

    from runtime.api import application

    async def start_configuration(_run_io):
        return SimpleNamespace(is_ready=True)

    async def stop_configuration():
        pass

    async def watch_executions(_manager):
        pass

    # The real ASGI startup, thread manager and SDK imports run without shared infrastructure.
    application.start_system_configuration = start_configuration
    application.stop_system_configuration = stop_configuration
    application.watch_executions = watch_executions
    application.configure_runtime_coordination = lambda *_args: None

    manager = application.runtime_thread_manager
    submit = manager.submit
    submitted_tasks = []

    def observe_submit(lane, spec, function, *args, **kwargs):
        submitted_tasks.append(spec.task_name)
        return submit(lane, spec, function, *args, **kwargs)

    manager.submit = observe_submit
    app = application.app
    lifespan = app.router.lifespan_context
    startup = False
    connections = []

    def audit(event, args):
        if startup and event == "socket.connect":
            connections.append(str(args[1]))
            raise AssertionError("Runtime startup attempted an outbound connection")

    sys.addaudithook(audit)

    @asynccontextmanager
    async def observe_startup(app):
        nonlocal startup
        startup = True
        async with lifespan(app):
            startup = False
            active_tasks = [execution.task_name for execution in manager.snapshot().executions]
            Path(evidence_path).write_text(json.dumps({
                "port": listener.getsockname()[1],
                "adapter_loaded": ADAPTER in sys.modules,
                "smol_adapter_loaded": SMOL_ADAPTER in sys.modules,
                "harness_loaded": HARNESS in sys.modules,
                "native_dependencies_loaded": NATIVE_DEPS in sys.modules,
                "warmup_tasks": submitted_tasks.count("agent-core-warmup"),
                "connections": connections,
                "agent_tasks": [
                    name for name in (*submitted_tasks, *active_tasks)
                    if name.startswith(("agent-run", "jiuwen-execution-loop"))
                ],
            }), encoding="utf-8")
            yield

    app.router.lifespan_context = observe_startup
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, lifespan="on", log_level="warning"))
        server.run(sockets=[listener])


def _start_runtime(core, tmp_path):
    evidence_path = tmp_path / "startup.json"
    log_path = tmp_path / "runtime.log"
    environment = dict(os.environ)
    environment.update(
        NEXENT_AGENT_CORE=core,
        NEXENT_RECOVERY_MODE="fixed_replicas",
        OPS_MONITORING_ENABLED="false",
        LOCAL_FILE_MONITORING_ENABLED="false",
        TRAJECTORY_READ_ENABLED="false",
        AGENT_WORKSPACE_ROOT=str(tmp_path / "workdir"),
    )
    paths = [ROOT / "sdk", ROOT, ROOT / "backend"]
    environment["PYTHONPATH"] = os.pathsep.join([*map(str, paths), environment.get("PYTHONPATH", "")])

    with log_path.open("w", encoding="utf-8") as log, httpx.Client(trust_env=False, timeout=0.5) as client:
        process = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), str(evidence_path)],
            cwd=tmp_path, env=environment, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 40
            while process.poll() is None and time.monotonic() < deadline:
                if evidence_path.is_file():
                    try:
                        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
                        readiness = client.get(f"http://127.0.0.1:{evidence['port']}/health/ready")
                        if readiness.status_code == 200:
                            assert readiness.json()["status"] == "ready"
                            return evidence
                    except (httpx.ConnectError, httpx.TimeoutException, json.JSONDecodeError):
                        pass
                time.sleep(0.05)
            pytest.fail(f"{core} Runtime never became ready:\n{log_path.read_text(encoding='utf-8')}")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                    pytest.fail(f"{core} Runtime did not release its listener on shutdown")


def test_runtime_warmup_jiuwen_loads_before_readiness(tmp_path):
    evidence = _start_runtime("jiuwen", tmp_path)
    assert evidence["adapter_loaded"] and evidence["harness_loaded"] and evidence["native_dependencies_loaded"]
    assert evidence["warmup_tasks"] == 1
    assert evidence["connections"] == evidence["agent_tasks"] == []
    assert not (tmp_path / "workdir").exists()


def test_runtime_warmup_smolagents_does_not_load_jiuwen(tmp_path):
    evidence = _start_runtime("smolagents", tmp_path)
    assert evidence["smol_adapter_loaded"]
    assert not evidence["adapter_loaded"] and not evidence["harness_loaded"]
    assert not evidence["native_dependencies_loaded"] and evidence["warmup_tasks"] == 1


if __name__ == "__main__":
    _serve(sys.argv[1])
