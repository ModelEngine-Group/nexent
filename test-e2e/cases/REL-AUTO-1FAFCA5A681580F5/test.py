# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""D5 graceful shutdown at the Runtime and Management lifecycle boundaries."""

import asyncio
import re
import sys
import time
from contextlib import asynccontextmanager
from types import ModuleType

import pytest
from fastapi import FastAPI

from contracts.constants import environment
from shared.cases import special_case_params

CASE_ID = "REL-AUTO-1FAFCA5A681580F5"
PENDING_TASKS = ("hang-task-1", "hang-task-2")
SECRET = re.compile(r"(?i)(bearer\s+[a-z0-9._~+/=-]{8,}|sk-[a-z0-9]{16,}"
                    r"|(?:api[_-]?key|access[_-]?key|secret|password|token)\s*[:=]\s*\S{6,})")


@pytest.fixture(autouse=True)
def isolate_branding_file_lock_import(monkeypatch):
    if sys.platform == "win32":
        # The app imports the Linux branding lock at startup. These selectors never use it.
        monkeypatch.setitem(sys.modules, "fcntl", ModuleType("fcntl"))


@pytest.mark.parametrize("case", special_case_params([CASE_ID]))
@pytest.mark.parametrize("shutdown_error", [False, True])
@pytest.mark.asyncio
async def test_runtime_lifespan_graceful_shutdown_order(case, monkeypatch, caplog, shutdown_error):
    assert case["id"] == CASE_ID
    # The lifecycle installs an owned processor below. Do not initialize the
    # deployment's archive when importing the app in this test process.
    monkeypatch.setattr("runtime.execution.trajectory.configure_runtime_trajectory", lambda: None)
    from runtime.api import application as runtime
    from nexent.core.agents.sandbox.execution import SandboxPoolManager

    manager = runtime.runtime_thread_manager
    events, budgets = [], []
    grace = 2

    async def noop(*args):
        return None

    @asynccontextmanager
    async def inactive_background_service(*_args):
        yield

    async def run(lane, _spec, function, *args):
        assert lane == "control-io"
        return function(*args)

    async def stop_streams(timeout):
        events.append("streams")
        budgets.append(timeout)
        return PENDING_TASKS

    async def stop_threads(timeout):
        events.append("threads")
        budgets.append(timeout)
        if shutdown_error:
            raise RuntimeError("controlled thread shutdown failure")

    def clear_default(actual):
        assert actual is manager
        events.append("clear-default")

    class Sandbox:
        def shutdown(self, _logger):
            events.append("sandbox")

    class Trajectory:
        def start(self, actual, _spec):
            assert actual is manager

        def request_stop(self):
            events.append("trajectory-stop-requested")

        def shutdown(self):
            events.append("trajectory")

    async def stop_configuration():
        events.append("configuration")

    monkeypatch.setattr(runtime, "NEXENT_RECOVERY_MODE", "fixed_replicas")
    monkeypatch.setattr(runtime, "RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS", grace)
    monkeypatch.setattr(runtime, "local_trajectory_processor", Trajectory())
    monkeypatch.setattr(runtime, "start_system_configuration", noop)
    monkeypatch.setattr(runtime, "stop_system_configuration", stop_configuration)
    monkeypatch.setattr(runtime, "configure_runtime_coordination", lambda *_: None)
    monkeypatch.setattr(runtime, "start_sandbox_proxy", lambda *args, **kwargs: None)
    for name in (
        "stop_sandbox_proxy", "_warm_agent_core", "watch_executions", "recover_pending_turns",
        "recover_first_turns", "recover_memory_jobs", "recover_pending_manual_projections",
    ):
        monkeypatch.setattr(runtime, name, noop)
    monkeypatch.setattr(runtime, "knowledge_lifespan", inactive_background_service)
    monkeypatch.setattr(runtime, "compaction_outbox_lifespan", inactive_background_service)
    monkeypatch.setattr(runtime.prepared_run_stops, "close", noop)
    monkeypatch.setattr(runtime.journal_follower, "close", noop)
    monkeypatch.setattr(runtime, "set_default_thread_manager", lambda *_: None)
    monkeypatch.setattr(runtime, "clear_default_thread_manager", clear_default)
    monkeypatch.setattr(runtime, "shutdown_agent_stream_tasks", stop_streams)
    monkeypatch.setattr(runtime.runtime_state_service, "set_thread_manager", lambda *_: None)
    monkeypatch.setattr(manager, "start", lambda: None)
    monkeypatch.setattr(manager, "run", run)
    monkeypatch.setattr(manager, "shutdown", stop_threads)
    monkeypatch.setattr(SandboxPoolManager, "_instance", Sandbox())

    async def exercise_lifespan():
        async with runtime.runtime_lifespan(FastAPI()):
            events.append("running")

    started = time.monotonic()
    if shutdown_error:
        with pytest.raises(RuntimeError, match="controlled thread shutdown failure"):
            await asyncio.wait_for(exercise_lifespan(), timeout=grace)
    else:
        await asyncio.wait_for(exercise_lifespan(), timeout=grace)
        assert time.monotonic() - started < grace
    assert events == ["running", "streams", "sandbox", "trajectory-stop-requested", "trajectory",
                      "configuration", "threads", "clear-default"]
    assert len(budgets) == 2 and 0 <= budgets[1] <= budgets[0] <= grace
    assert any("Agent stream tasks exceeded shutdown grace" in log.message
               and all(name in log.message for name in PENDING_TASKS) for log in caplog.records)
    assert all(not SECRET.search(log.getMessage()) for log in caplog.records)


@pytest.mark.parametrize("case", special_case_params([CASE_ID]))
@pytest.mark.asyncio
async def test_stream_shutdown_cancels_owned_task_and_reports_pending(case, monkeypatch):
    assert case["id"] == CASE_ID
    from runtime.execution import threads as thread_management

    entered, release = asyncio.Event(), asyncio.Event()

    async def delayed_cancel():
        try:
            entered.set()
            await asyncio.Future()
        finally:
            await release.wait()

    task = asyncio.create_task(delayed_cancel(), name="case-owned-stream")
    monkeypatch.setattr(thread_management, "agent_stream_producer_tasks", {task})
    for registry in ("external_memory_ingest_tasks", "fa_extraction_tasks", "channel_cleanup_tasks"):
        monkeypatch.setattr(thread_management, registry, set())
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        pending = await asyncio.wait_for(thread_management.shutdown_agent_stream_tasks(timeout=0.02), timeout=1)
        assert pending == (task.get_name(),)
        assert task.cancelling() == 1
    finally:
        release.set()
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=1)
    assert task.cancelled()


@pytest.mark.parametrize("case", special_case_params([CASE_ID]))
@pytest.mark.asyncio
async def test_management_owns_scheduler_lifecycle(case, monkeypatch):
    assert case["id"] == CASE_ID
    from management.api.system.application import automation_lifespan
    from management.services.automation.scheduler import agent_automation_scheduler

    events = []

    async def start(*, fixed_replicas):
        assert fixed_replicas
        events.append("start")

    async def stop():
        events.append("stop")

    monkeypatch.setattr(environment, "NEXENT_RECOVERY_MODE", "fixed_replicas")
    monkeypatch.setattr(agent_automation_scheduler, "start", start)
    monkeypatch.setattr(agent_automation_scheduler, "stop", stop)
    async with automation_lifespan():
        events.append("running")
    assert events == ["start", "running", "stop"]
