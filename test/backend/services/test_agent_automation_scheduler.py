# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import asyncio
import importlib
import sys
import types
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest

from nexent.scheduler import ClaimedJob, ExecutionLease
from contracts.system.settings_catalog import DEFAULT_CATALOG
from test.backend.configuration.test_catalog import EXPECTED_DEFAULTS


def _load_scheduler_with_runner_stub(monkeypatch):
    runner_module = types.ModuleType("management.services.automation.runner")

    class _Runner:
        async def execute_task(self, task, trigger_type="SCHEDULED", lease_owner=None):
            return {
                "task_id": task.get("task_id"),
                "status": "SUCCEEDED",
                "lease_owner": lease_owner,
            }

    runner_module.agent_automation_runner = _Runner()
    monkeypatch.setitem(sys.modules, "management.services.automation.runner", runner_module)
    sys.modules.pop("management.services.automation.scheduler", None)
    module = importlib.import_module("management.services.automation.scheduler")

    async def run_inline(_task_name, func, *args, **kwargs):
        kwargs.pop("lane", None)
        kwargs.pop("owner", None)
        return func(*args, **kwargs)

    monkeypatch.setattr(module, "run_blocking", run_inline)
    monkeypatch.setattr(module.agent_automation_db, "list_pending_projections", lambda *_args: [])
    return module


@pytest.mark.asyncio
async def test_start_pins_replica_mode_before_store_recovery(monkeypatch):
    scheduler_module = _load_scheduler_with_runner_stub(monkeypatch)
    monkeypatch.setattr(scheduler_module, "AGENT_AUTOMATION_ENABLED", True)
    application = scheduler_module.AgentAutomationScheduler()
    recover = AsyncMock()
    monkeypatch.setattr(scheduler_module, "run_blocking", recover)

    async def start():
        if not scheduler.is_running:
            await application._store.recover()
            scheduler.is_running = True

    scheduler = types.SimpleNamespace(start=AsyncMock(side_effect=start), stop=AsyncMock(), is_running=False)
    monkeypatch.setattr(application, "_scheduler", scheduler)
    monkeypatch.setattr(application, "_recover_projections", AsyncMock())

    try:
        await application.start(fixed_replicas=True)
        await application.start()
        assert application._store.fixed_replicas is True
        recover.assert_not_awaited()
    finally:
        await application.stop()


@pytest.mark.asyncio
async def test_store_recovers_orphans_before_releasing_all_locks(monkeypatch):
    scheduler_module = _load_scheduler_with_runner_stub(monkeypatch)
    calls = []
    monkeypatch.setattr(
        scheduler_module.agent_automation_db,
        "recover_orphaned_runs",
        lambda: calls.append("recover"),
    )
    monkeypatch.setattr(
        scheduler_module.agent_automation_db,
        "release_all_task_locks",
        lambda: calls.append("release"),
    )
    await scheduler_module.AgentAutomationLeaseStore().recover()

    assert calls == ["recover", "release"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fixed_replicas, distributed, restart_confirmed",
    [(False, False, True), (False, True, True), (False, True, False), (True, True, True)],
)
async def test_store_skips_missed_recurring_fires_on_restart(monkeypatch, fixed_replicas, distributed, restart_confirmed):
    scheduler_module = _load_scheduler_with_runner_stub(monkeypatch)
    recovery_time = datetime(2026, 7, 20, 3, 0, tzinfo=timezone.utc)
    missed_fire = datetime(2026, 7, 18, 2, 0, tzinfo=timezone.utc)
    claimed_task = {
        "task_id": 42,
        "tenant_id": "tenant",
        "user_id": "user",
        "schedule_config": {
            "mode": "RECURRING",
            "rule_type": "CRON",
            "timezone": "Asia/Shanghai",
            "start_at": "2026-07-01T10:00:00+08:00",
            "cron_expr": "0 10 * * *",
        },
        "fire_count": 3,
        "schedule_mode": "RECURRING",
        "next_fire_at": missed_fire,
    }
    update = {}

    monkeypatch.setattr(scheduler_module.environment, "IS_DEPLOYED_BY_KUBERNETES", distributed)
    monkeypatch.setattr(scheduler_module.environment, "NEXENT_SANDBOX_PROVIDER", "kubernetes")
    status = AsyncMock(return_value=types.SimpleNamespace(restart_cutoff=recovery_time if restart_confirmed else None))
    monkeypatch.setattr(scheduler_module, "_agentos_client", lambda: types.SimpleNamespace(recovery_status=status))
    monkeypatch.setattr(scheduler_module, "_utcnow", lambda: recovery_time)
    recovery_calls = []
    monkeypatch.setattr(scheduler_module.agent_automation_db, "recover_orphaned_runs", lambda: recovery_calls.append("runs"))
    monkeypatch.setattr(scheduler_module.agent_automation_db, "release_all_task_locks", lambda: recovery_calls.append("locks"))
    monkeypatch.setattr(
        scheduler_module.agent_automation_db,
        "claim_due_tasks",
        lambda owner_id, limit, lease_seconds: [claimed_task],
    )
    monkeypatch.setattr(
        scheduler_module.agent_automation_db,
        "update_task_if_lock_owner",
        lambda task_id, tenant_id, user_id, owner_id, values: update.update(values) or values,
    )

    store = scheduler_module.AgentAutomationLeaseStore()
    store.fixed_replicas = fixed_replicas
    await store.recover()
    jobs = await store.claim_due("scheduler-a", 2, 120)

    assert status.await_count == (2 if distributed and not fixed_replicas else 0)
    assert recovery_calls == ([] if distributed or fixed_replicas else ["runs", "locks"])
    if fixed_replicas or not restart_confirmed:
        assert jobs == [ClaimedJob(job_id=42, payload=claimed_task)]
        assert update == {}
        return

    assert jobs == []
    assert update["next_fire_at"] == datetime(2026, 7, 21, 2, 0, tzinfo=timezone.utc)
    assert update["misfire_policy"] == "SKIP"
    assert update["status"] == "ACTIVE"
    assert update["lock_owner"] is None
    assert update["lock_until"] is None
    assert "fire_count" not in update
    assert "last_error" not in update


@pytest.mark.asyncio
async def test_store_keeps_once_and_post_recovery_occurrences_runnable(monkeypatch):
    scheduler_module = _load_scheduler_with_runner_stub(monkeypatch)
    recovery_time = datetime(2026, 7, 20, 3, 0, tzinfo=timezone.utc)
    tasks = [
        {
            "task_id": 1,
            "schedule_mode": "ONCE",
            "next_fire_at": datetime(2026, 7, 18, 2, 0, tzinfo=timezone.utc),
        },
        {
            "task_id": 2,
            "schedule_mode": "RECURRING",
            "next_fire_at": recovery_time,
        },
    ]

    monkeypatch.setattr(scheduler_module, "_utcnow", lambda: recovery_time)
    monkeypatch.setattr(scheduler_module.agent_automation_db, "recover_orphaned_runs", lambda: None)
    monkeypatch.setattr(scheduler_module.agent_automation_db, "release_all_task_locks", lambda: None)
    monkeypatch.setattr(
        scheduler_module.agent_automation_db,
        "claim_due_tasks",
        lambda owner_id, limit, lease_seconds: tasks,
    )

    store = scheduler_module.AgentAutomationLeaseStore()
    await store.recover()
    jobs = await store.claim_due("scheduler-a", 2, 120)

    assert [job.job_id for job in jobs] == [1, 2]


@pytest.mark.asyncio
async def test_executor_passes_lease_owner_as_fencing_token(monkeypatch):
    scheduler_module = _load_scheduler_with_runner_stub(monkeypatch)
    captured = {}

    async def fake_execute(task, trigger_type="SCHEDULED", lease_owner=None):
        captured.update(task=task, trigger_type=trigger_type, lease_owner=lease_owner)

    monkeypatch.setattr(scheduler_module.agent_automation_runner, "execute_task", fake_execute)
    job = ClaimedJob(job_id=42, payload={"task_id": 42})
    lease = ExecutionLease(job_id=42, owner_id="scheduler-a")

    await scheduler_module.execute_agent_automation(job, lease)

    assert captured == {
        "task": {"task_id": 42},
        "trigger_type": "SCHEDULED",
        "lease_owner": "scheduler-a",
    }


@pytest.mark.asyncio
async def test_store_pauses_invalid_string_misfire_after_restart(monkeypatch):
    scheduler_module = _load_scheduler_with_runner_stub(monkeypatch)
    updates = []
    task = {
        "task_id": 42,
        "tenant_id": "tenant",
        "user_id": "user",
        "schedule_mode": "RECURRING",
        "next_fire_at": "2026-07-18T02:00:00",
        "schedule_config": {"mode": "RECURRING", "rule_type": "CRON"},
    }
    store = scheduler_module.AgentAutomationLeaseStore()
    store._recovery_time = datetime(2026, 7, 20, 3, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        scheduler_module.agent_automation_db,
        "update_task_if_lock_owner",
        lambda *args: updates.append(args[-1]) or None,
    )

    assert await store._skip_claimed_misfire(task, "scheduler-a") is True
    assert updates[0]["status"] == "PAUSED_BY_SYSTEM"
    assert updates[0]["next_fire_at"] is None
    assert updates[0]["last_error"] == "Invalid schedule configuration during restart recovery."


@pytest.mark.asyncio
async def test_store_completes_misfire_without_future_occurrence(monkeypatch):
    scheduler_module = _load_scheduler_with_runner_stub(monkeypatch)
    updates = []
    task = {
        "task_id": 42,
        "tenant_id": "tenant",
        "user_id": "user",
        "schedule_mode": "RECURRING",
        "next_fire_at": datetime(2026, 7, 18, 2, 0, tzinfo=timezone.utc),
        "schedule_config": {
            "mode": "RECURRING",
            "rule_type": "INTERVAL",
            "timezone": "UTC",
            "start_at": "2026-07-01T00:00:00+00:00",
            "interval_seconds": 60,
        },
    }
    store = scheduler_module.AgentAutomationLeaseStore()
    store._recovery_time = datetime(2026, 7, 20, 3, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(scheduler_module, "compute_next_fire_at", lambda *args: None)
    monkeypatch.setattr(
        scheduler_module.agent_automation_db,
        "update_task_if_lock_owner",
        lambda *args: updates.append(args[-1]) or args[-1],
    )

    assert await store._skip_claimed_misfire(task, "scheduler-a") is True
    assert updates[0]["status"] == "COMPLETED"


@pytest.mark.asyncio
async def test_store_renews_and_releases_owner_lease(monkeypatch):
    scheduler_module = _load_scheduler_with_runner_stub(monkeypatch)
    monkeypatch.setattr(scheduler_module.agent_automation_db, "renew_task_lock", lambda *args: True)
    monkeypatch.setattr(scheduler_module.agent_automation_db, "release_task_lock", lambda *args: True)
    store = scheduler_module.AgentAutomationLeaseStore()

    assert await store.renew("42", "scheduler-a", 30) is True
    assert await store.release("42", "scheduler-a") is True


@pytest.mark.asyncio
async def test_scheduler_wrapper_honors_feature_flag_and_delegates_lifecycle(monkeypatch):
    scheduler_module = _load_scheduler_with_runner_stub(monkeypatch)
    service = scheduler_module.AgentAutomationScheduler()
    inner = types.SimpleNamespace(
        owner_id="scheduler-a",
        is_running=True,
        start=AsyncMock(),
        stop=AsyncMock(),
    )
    service._scheduler = inner

    assert service.instance_id == "scheduler-a"
    assert service.is_running is True

    monkeypatch.setattr(scheduler_module, "AGENT_AUTOMATION_ENABLED", False)
    await service.start()
    inner.start.assert_not_awaited()
    recovery = service._recovery_task
    assert recovery is not None

    monkeypatch.setattr(scheduler_module, "AGENT_AUTOMATION_ENABLED", True)
    await service.start()
    assert service._recovery_task is recovery
    await service.stop()
    assert recovery.done()
    inner.start.assert_awaited_once()
    inner.stop.assert_awaited_once()


def test_scheduler_replaces_config_without_stopping_or_restarting(monkeypatch):
    scheduler_module = _load_scheduler_with_runner_stub(monkeypatch)
    initial = scheduler_module.SchedulerConfig(poll_interval_seconds=5)
    inner = types.SimpleNamespace(
        config=initial,
        start=AsyncMock(),
        stop=AsyncMock(),
    )
    service = scheduler_module.AgentAutomationScheduler()
    service._scheduler = inner
    snapshot = DEFAULT_CATALOG.build_snapshot(
        {
            **EXPECTED_DEFAULTS,
            "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS": 11,
            "AGENT_AUTOMATION_MAX_CONCURRENT_RUNS": 1,
            "AGENT_AUTOMATION_LEASE_SECONDS": 45,
            "AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS": 10,
        }
    )
    listeners = {}
    unsubscribe = Mock()
    subscribe = Mock(side_effect=lambda listener: listeners.update(callback=listener) or unsubscribe)
    from infrastructure.system_configuration import runtime as runtime_module

    monkeypatch.setattr(runtime_module, "get_config_snapshot", lambda: snapshot)
    monkeypatch.setattr(runtime_module, "add_configuration_listener", subscribe)

    service._subscribe_configuration()
    service._subscribe_configuration()

    assert inner.config.poll_interval_seconds == 11
    assert inner.config.max_concurrency == 1
    assert inner.config.lease_seconds == 45
    assert inner.config.shutdown_grace_seconds == 10
    subscribe.assert_called_once()
    inner.start.assert_not_called()
    inner.stop.assert_not_called()

    changed = DEFAULT_CATALOG.build_snapshot(
        {
            **EXPECTED_DEFAULTS,
            "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS": 7,
            "AGENT_AUTOMATION_MAX_CONCURRENT_RUNS": 3,
            "AGENT_AUTOMATION_LEASE_SECONDS": 90,
            "AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS": 20,
        }
    )
    listeners["callback"](snapshot, changed)
    assert inner.config.poll_interval_seconds == 7
    assert inner.config.max_concurrency == 3
    assert inner.config.lease_seconds == 90
    assert inner.config.shutdown_grace_seconds == 20

    unchanged = inner.config
    listeners["callback"](changed, changed)
    assert inner.config is unchanged

    service._unsubscribe_configuration()
    unsubscribe.assert_called_once()


def test_scheduler_logs_when_first_configuration_snapshot_is_not_loaded(monkeypatch):
    scheduler_module = _load_scheduler_with_runner_stub(monkeypatch)
    service = scheduler_module.AgentAutomationScheduler()
    from infrastructure.system_configuration import runtime as runtime_module

    unsubscribe = Mock()
    monkeypatch.setattr(
        runtime_module, "add_configuration_listener", Mock(return_value=unsubscribe)
    )
    monkeypatch.setattr(
        runtime_module,
        "get_config_snapshot",
        Mock(side_effect=runtime_module.ConfigurationNotReadyError("not ready")),
    )
    warnings = []
    monkeypatch.setattr(
        scheduler_module.logger,
        "warning",
        lambda message, *args: warnings.append(message % args),
    )

    service._subscribe_configuration()

    assert warnings == [
        "Automation scheduler started before the first configuration snapshot was loaded"
    ]
    assert service._configuration_subscription.is_subscribed is True
    service._unsubscribe_configuration()
    unsubscribe.assert_called_once()


@pytest.mark.asyncio
async def test_recovery_loop_sleeps_with_the_hot_reloaded_poll_interval(monkeypatch):
    scheduler_module = _load_scheduler_with_runner_stub(monkeypatch)
    service = scheduler_module.AgentAutomationScheduler()
    service._scheduler = types.SimpleNamespace(
        config=types.SimpleNamespace(poll_interval_seconds=2.5)
    )
    reconcile = AsyncMock(side_effect=RuntimeError("offline"))
    service._store = types.SimpleNamespace(reconcile_pending_projection=reconcile)
    sleeps = []

    async def stop_after_sleep(delay):
        sleeps.append(delay)
        raise asyncio.CancelledError

    monkeypatch.setattr(scheduler_module.asyncio, "sleep", stop_after_sleep)
    with pytest.raises(asyncio.CancelledError):
        await service._recover_projections()

    assert sleeps == [2.5]
    reconcile.assert_awaited_once()


@pytest.mark.asyncio
async def test_projection_poll_advances_past_a_temporarily_unavailable_run(monkeypatch):
    module = _load_scheduler_with_runner_stub(monkeypatch)
    store = module.AgentAutomationLeaseStore()
    cursors = []

    def pending(cursor, limit):
        assert limit == 1
        cursors.append(cursor)
        return {0: [{"run_id": 5}], 5: [{"run_id": 9}], 9: []}[cursor]

    monkeypatch.setattr(module.agent_automation_db, "list_pending_projections", pending)
    recover = AsyncMock(side_effect=[RuntimeError("offline"), None, None])
    monkeypatch.setattr(module.agent_automation_runner, "recover_prepared_run", recover, raising=False)
    for _ in range(4):
        await store.reconcile_pending_projection()

    assert cursors == [0, 5, 9, 0]
    assert [call.args[0]["run_id"] for call in recover.await_args_list] == [5, 9, 5]


@pytest.mark.asyncio
async def test_scoped_scheduler_defers_claims_when_runtime_ownership_is_unknown(monkeypatch):
    module = _load_scheduler_with_runner_stub(monkeypatch)
    monkeypatch.setattr(module.AgentAutomationLeaseStore, "_uses_scoped_recovery", staticmethod(lambda: True))
    unavailable = AsyncMock(side_effect=RuntimeError("ownership unknown"))
    monkeypatch.setattr(module, "_agentos_client", lambda: types.SimpleNamespace(recovery_status=unavailable))
    claim = Mock()
    orphan_recovery = Mock()
    monkeypatch.setattr(module.agent_automation_db, "claim_due_tasks", claim)
    monkeypatch.setattr(module.agent_automation_db, "recover_orphaned_runs", orphan_recovery)

    store = module.AgentAutomationLeaseStore()
    with pytest.raises(RuntimeError, match="ownership unknown"):
        await store.recover()
    with pytest.raises(RuntimeError, match="ownership unknown"):
        await store.claim_due("scheduler-a", 1, 120)

    claim.assert_not_called()
    orphan_recovery.assert_not_called()
