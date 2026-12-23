# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for memory_dreaming_scheduler (DreamingLeaseStore, execute_dreaming, DreamingScheduler)."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytestmark = pytest.mark.anyio


@pytest.fixture
def mock_consts(monkeypatch):
    monkeypatch.setattr(
        "management.services.memory.dreaming.scheduler.DREAMING_SCHEDULER_ENABLED", True
    )


@pytest.fixture
def inline_to_thread(monkeypatch):
    """Keep adapter unit tests deterministic and free of executor threads."""

    async def run_inline(_task_name, func, *args, **kwargs):
        kwargs.pop("lane", None)
        kwargs.pop("owner", None)
        return func(*args, **kwargs)

    monkeypatch.setattr(
        "management.services.memory.dreaming.scheduler.run_blocking",
        run_inline,
    )


# ---------------------------------------------------------------------------
# DreamingLeaseStore
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_lease_store_recover(monkeypatch, inline_to_thread):
    from management.services.memory.dreaming.scheduler import DreamingLeaseStore

    mock_recover = MagicMock(return_value=3)
    monkeypatch.setattr(
        "management.services.memory.dreaming.scheduler.memory_dreaming_db.recover_stale",
        mock_recover,
    )

    store = DreamingLeaseStore()
    await store.recover()

    mock_recover.assert_called_once_with(True)


@pytest.mark.asyncio
async def test_lease_store_claim_due_returns_job(monkeypatch, inline_to_thread):
    from management.services.memory.dreaming.scheduler import DreamingLeaseStore

    row = {
        "run_id": 42,
        "tenant_id": "t",
        "user_id": "u",
        "agent_id": "a",
        "trigger_source": "manual",
    }
    monkeypatch.setattr(
        "management.services.memory.dreaming.scheduler.memory_dreaming_db.claim_queued",
        lambda owner_id, lease_seconds: row,
    )
    materialize = MagicMock(return_value=1)
    monkeypatch.setattr(
        "management.services.memory.dreaming.scheduler.memory_dreaming_db.materialize_due_schedules",
        materialize,
    )

    store = DreamingLeaseStore()
    recover = MagicMock()
    monkeypatch.setattr("management.services.memory.dreaming.scheduler.memory_dreaming_db.recover_stale", recover)
    jobs = await store.claim_due("worker-1", 1, 120.0)

    recover.assert_called_once_with()
    assert len(jobs) == 1
    assert jobs[0].job_id == 42
    assert jobs[0].payload == row
    materialize.assert_called_once_with(1)


@pytest.mark.asyncio
async def test_lease_store_claim_due_returns_empty(monkeypatch, inline_to_thread):
    from management.services.memory.dreaming.scheduler import DreamingLeaseStore

    monkeypatch.setattr(
        "management.services.memory.dreaming.scheduler.memory_dreaming_db.claim_queued",
        lambda owner_id, lease_seconds: None,
    )
    monkeypatch.setattr(
        "management.services.memory.dreaming.scheduler.memory_dreaming_db.materialize_due_schedules",
        lambda limit: 0,
    )

    store = DreamingLeaseStore()
    monkeypatch.setattr("management.services.memory.dreaming.scheduler.memory_dreaming_db.recover_stale", lambda: 0)
    jobs = await store.claim_due("worker-1", 1, 120.0)

    assert jobs == []


@pytest.mark.asyncio
async def test_lease_store_renew(monkeypatch, inline_to_thread):
    from management.services.memory.dreaming.scheduler import DreamingLeaseStore

    mock_renew = MagicMock(return_value=True)
    monkeypatch.setattr(
        "management.services.memory.dreaming.scheduler.memory_dreaming_db.renew_lease",
        mock_renew,
    )

    store = DreamingLeaseStore()
    result = await store.renew(42, "worker-1", 120.0)

    assert result is True
    mock_renew.assert_called_once_with(42, "worker-1", 120.0)


@pytest.mark.asyncio
async def test_lease_store_release(monkeypatch, inline_to_thread):
    from management.services.memory.dreaming.scheduler import DreamingLeaseStore

    mock_release = MagicMock(return_value=True)
    monkeypatch.setattr(
        "management.services.memory.dreaming.scheduler.memory_dreaming_db.release_lease",
        mock_release,
    )

    store = DreamingLeaseStore()
    result = await store.release(42, "worker-1")

    assert result is True
    mock_release.assert_called_once_with(42, "worker-1")


# ---------------------------------------------------------------------------
# execute_dreaming
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_execute_dreaming_success(monkeypatch, inline_to_thread):
    from nexent.scheduler import ClaimedJob
    from management.services.memory.dreaming.scheduler import execute_dreaming

    mock_run = MagicMock()
    mock_service = MagicMock()
    mock_service.run = mock_run
    monkeypatch.setattr(
        "management.services.memory.dreaming.service.get_memory_dreaming_service",
        lambda: mock_service,
    )

    job = ClaimedJob(
        job_id=42,
        payload={
            "tenant_id": "t",
            "user_id": "u",
            "agent_id": "a",
            "trigger_source": "scheduler",
        },
    )
    lease = MagicMock()

    await execute_dreaming(job, lease)

    mock_run.assert_called_once_with(
        tenant_id="t",
        user_id="u",
        agent_id="a",
        run_id=42,
        trigger_source="scheduler",
    )


@pytest.mark.asyncio
async def test_execute_dreaming_failure_raises(monkeypatch, inline_to_thread):
    from nexent.scheduler import ClaimedJob
    from management.services.memory.dreaming.scheduler import execute_dreaming

    mock_service = MagicMock()
    mock_service.run = MagicMock(side_effect=RuntimeError("model down"))
    monkeypatch.setattr(
        "management.services.memory.dreaming.service.get_memory_dreaming_service",
        lambda: mock_service,
    )

    job = ClaimedJob(
        job_id=42,
        payload={
            "tenant_id": "t",
            "user_id": "u",
            "agent_id": "a",
            "trigger_source": "manual",
        },
    )
    lease = MagicMock()

    with pytest.raises(RuntimeError, match="model down"):
        await execute_dreaming(job, lease)


# ---------------------------------------------------------------------------
# DreamingScheduler
# ---------------------------------------------------------------------------


def test_dreaming_scheduler_properties(monkeypatch, mock_consts):
    with patch("management.services.memory.dreaming.scheduler.LeaseScheduler") as MockScheduler:
        mock_instance = MagicMock()
        mock_instance.owner_id = "worker-abc"
        mock_instance.is_running = True
        MockScheduler.return_value = mock_instance

        from management.services.memory.dreaming.scheduler import DreamingScheduler

        scheduler = DreamingScheduler()

        assert scheduler.instance_id == "worker-abc"
        assert scheduler.is_running is True


@pytest.mark.asyncio
async def test_dreaming_scheduler_start_disabled(monkeypatch):
    monkeypatch.setattr(
        "management.services.memory.dreaming.scheduler.DREAMING_SCHEDULER_ENABLED", False
    )

    with patch("management.services.memory.dreaming.scheduler.LeaseScheduler") as MockScheduler:
        mock_instance = AsyncMock()
        MockScheduler.return_value = mock_instance

        from management.services.memory.dreaming.scheduler import DreamingScheduler

        scheduler = DreamingScheduler()
        await scheduler.start()

        mock_instance.start.assert_not_called()


@pytest.mark.asyncio
async def test_dreaming_scheduler_start_enabled(monkeypatch, mock_consts):
    with patch("management.services.memory.dreaming.scheduler.LeaseScheduler") as MockScheduler:
        mock_instance = AsyncMock()
        MockScheduler.return_value = mock_instance

        from management.services.memory.dreaming.scheduler import DreamingScheduler

        scheduler = DreamingScheduler()
        await scheduler.start()

        mock_instance.start.assert_called_once()


@pytest.mark.asyncio
async def test_dreaming_scheduler_stop(monkeypatch, mock_consts):
    with patch("management.services.memory.dreaming.scheduler.LeaseScheduler") as MockScheduler:
        mock_instance = AsyncMock()
        MockScheduler.return_value = mock_instance

        from management.services.memory.dreaming.scheduler import DreamingScheduler

        scheduler = DreamingScheduler()
        await scheduler.stop()

        mock_instance.stop.assert_called_once()


def test_dreaming_scheduler_replaces_config_without_restart(monkeypatch):
    from contracts.system.settings_catalog import DEFAULT_CATALOG
    from management.services.memory.dreaming import scheduler as scheduler_module
    from nexent.scheduler import SchedulerConfig
    from test.backend.configuration.test_catalog import EXPECTED_DEFAULTS

    initial = SchedulerConfig(
        poll_interval_seconds=5.0,
        lease_seconds=120.0,
        max_concurrency=2,
    )
    inner = MagicMock()
    inner.config = initial
    scheduler = scheduler_module.DreamingScheduler()
    scheduler._scheduler = inner
    snapshot = DEFAULT_CATALOG.build_snapshot(
        {
            **EXPECTED_DEFAULTS,
            "DREAMING_SCHEDULER_POLL_SECONDS": 9.0,
            "DREAMING_SCHEDULER_LEASE_SECONDS": 44.0,
            "DREAMING_SCHEDULER_MAX_CONCURRENCY": 1,
        }
    )
    listeners = {}
    unsubscribe = MagicMock()
    subscribe = MagicMock(
        side_effect=lambda listener: listeners.update(callback=listener) or unsubscribe
    )
    from infrastructure.system_configuration import runtime as runtime_module

    monkeypatch.setattr(runtime_module, "get_config_snapshot", lambda: snapshot)
    monkeypatch.setattr(runtime_module, "add_configuration_listener", subscribe)

    scheduler._subscribe_configuration()
    scheduler._subscribe_configuration()

    assert inner.config.poll_interval_seconds == 9.0
    assert inner.config.lease_seconds == 44.0
    assert inner.config.max_concurrency == 1
    subscribe.assert_called_once()
    inner.start.assert_not_called()
    inner.stop.assert_not_called()

    changed = DEFAULT_CATALOG.build_snapshot(
        {
            **EXPECTED_DEFAULTS,
            "DREAMING_SCHEDULER_POLL_SECONDS": 7.0,
            "DREAMING_SCHEDULER_LEASE_SECONDS": 66.0,
            "DREAMING_SCHEDULER_MAX_CONCURRENCY": 3,
        }
    )
    listeners["callback"](snapshot, changed)
    assert inner.config.poll_interval_seconds == 7.0
    assert inner.config.max_concurrency == 3
    assert inner.config.lease_seconds == 66.0

    unchanged = inner.config
    listeners["callback"](changed, changed)
    assert inner.config is unchanged

    scheduler._unsubscribe_configuration()
    unsubscribe.assert_called_once()


def test_dreaming_scheduler_logs_when_first_configuration_snapshot_is_not_loaded(
    monkeypatch,
):
    from management.services.memory.dreaming import scheduler as scheduler_module
    from infrastructure.system_configuration import runtime as runtime_module

    scheduler = scheduler_module.DreamingScheduler()
    unsubscribe = MagicMock()
    monkeypatch.setattr(
        runtime_module, "add_configuration_listener", MagicMock(return_value=unsubscribe)
    )
    monkeypatch.setattr(
        runtime_module,
        "get_config_snapshot",
        MagicMock(side_effect=runtime_module.ConfigurationNotReadyError("not ready")),
    )
    warnings = []
    monkeypatch.setattr(
        scheduler_module.logger,
        "warning",
        lambda message, *args: warnings.append(message % args),
    )

    scheduler._subscribe_configuration()

    assert warnings == [
        "Dreaming scheduler started before the first configuration snapshot was loaded"
    ]
    assert scheduler._configuration_subscription.is_subscribed is True
    scheduler._unsubscribe_configuration()
    unsubscribe.assert_called_once()
