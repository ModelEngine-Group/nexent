# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
from datetime import datetime, timezone

import pytest

from nexent.scheduler import (
    ClaimedJob,
    ExecutionLease,
    LeaseScheduler,
    ScheduleMode,
    SchedulerConfig,
    ScheduleRuleType,
    ScheduleSpec,
    compute_next_fire_at,
)
from nexent.scheduler import triggers as trigger_engine


async def _wait_until(predicate, timeout=1.0):
    async def wait_loop():
        while not predicate():
            await asyncio.sleep(0.005)

    await asyncio.wait_for(wait_loop(), timeout=timeout)


class MemoryLeaseStore:
    def __init__(self, jobs):
        self.due = list(jobs)
        self.owners = {}
        self.claim_limits = []
        self.recover_count = 0
        self.renew_result = True
        self.claim_failures = 0
        self.recover_failures = 0

    async def recover(self):
        self.recover_count += 1
        if self.recover_failures:
            self.recover_failures -= 1
            raise RuntimeError("database unavailable during recovery")

    async def claim_due(self, owner_id, limit, lease_seconds):
        self.claim_limits.append(limit)
        if self.claim_failures:
            self.claim_failures -= 1
            raise RuntimeError("database unavailable")
        claimed = []
        while self.due and len(claimed) < limit:
            job = self.due.pop(0)
            self.owners[job.job_id] = owner_id
            claimed.append(job)
        return claimed

    async def renew(self, job_id, owner_id, lease_seconds):
        return self.renew_result and self.owners.get(job_id) == owner_id

    async def release(self, job_id, owner_id):
        if self.owners.get(job_id) != owner_id:
            return False
        self.owners.pop(job_id)
        return True


def _config(**overrides):
    values = {
        "poll_interval_seconds": 0.01,
        "lease_seconds": 0.09,
        "max_concurrency": 2,
        "shutdown_grace_seconds": 0.05,
        "error_backoff_seconds": 0.01,
        "max_error_backoff_seconds": 0.02,
    }
    values.update(overrides)
    return SchedulerConfig(**values)


@pytest.mark.asyncio
async def test_lease_loss_cancels_stale_executor():
    store = MemoryLeaseStore([ClaimedJob(1, {"id": 1})])
    store.renew_result = False
    canceled = asyncio.Event()
    observed_lost = []

    async def execute(job, lease):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            observed_lost.append(lease.lost.is_set())
            canceled.set()
            raise

    scheduler = LeaseScheduler(store, execute, _config(max_concurrency=1), owner_id="scheduler-a")
    await scheduler.start()
    await asyncio.wait_for(canceled.wait(), timeout=1)
    await scheduler.stop()

    assert observed_lost == [True]


@pytest.mark.asyncio
async def test_renewal_keeps_lease_duration_used_for_database_renewal(monkeypatch):
    store = MemoryLeaseStore([])
    scheduler = LeaseScheduler(
        store,
        lambda job, lease: asyncio.Event().wait(),
        _config(lease_seconds=0.3),
        owner_id="scheduler-a",
    )
    renewals = []
    sleeps = []

    async def renew(job_id, owner_id, lease_seconds):
        renewals.append(lease_seconds)
        if len(renewals) == 1:
            # A hot configuration change lands while the database renewal is in flight.
            scheduler.config = _config(lease_seconds=3.0)
        return True

    async def fake_sleep(delay):
        sleeps.append(delay)
        if len(sleeps) == 3:
            raise asyncio.CancelledError

    store.renew = renew
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    execution = asyncio.create_task(asyncio.Event().wait())
    lease = ExecutionLease(job_id=1, owner_id="scheduler-a")
    with pytest.raises(asyncio.CancelledError):
        await scheduler._renew_lease(ClaimedJob(1, {}), lease, execution, 0.3)
    execution.cancel()
    await asyncio.gather(execution, return_exceptions=True)

    assert renewals == [0.3, 3.0]
    # The first renewal used 0.3, so the heartbeat after it must wait 0.1,
    # not the 1.0 derived from the configuration that replaced it mid-renewal.
    assert sleeps == pytest.approx([0.1, 0.1, 1.0])


@pytest.mark.asyncio
async def test_renewal_retries_after_a_transient_database_error(monkeypatch):
    store = MemoryLeaseStore([])
    scheduler = LeaseScheduler(
        store,
        lambda job, lease: asyncio.Event().wait(),
        _config(lease_seconds=0.3),
        owner_id="scheduler-a",
    )
    attempts = []
    sleeps = []

    async def renew(job_id, owner_id, lease_seconds):
        attempts.append(lease_seconds)
        if len(attempts) == 1:
            raise RuntimeError("database unavailable")
        return True

    async def fake_sleep(delay):
        sleeps.append(delay)
        if len(sleeps) == 3:
            raise asyncio.CancelledError

    store.renew = renew
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    execution = asyncio.create_task(asyncio.Event().wait())
    lease = ExecutionLease(job_id=1, owner_id="scheduler-a")
    with pytest.raises(asyncio.CancelledError):
        await scheduler._renew_lease(ClaimedJob(1, {}), lease, execution, 0.3)
    execution.cancel()
    await asyncio.gather(execution, return_exceptions=True)

    assert attempts == [0.3, 0.3]
    # A failed renewal retries after min(1.0, lease / 6) before the deadline.
    assert sleeps == pytest.approx([0.1, 0.05, 0.1])


@pytest.mark.asyncio
async def test_claim_lease_duration_sets_the_first_renewal_interval(monkeypatch):
    store = MemoryLeaseStore([ClaimedJob(1, {"id": 1})])
    scheduler = LeaseScheduler(
        store,
        lambda job, lease: asyncio.Event().wait(),
        _config(lease_seconds=0.3, max_concurrency=1),
        owner_id="scheduler-a",
    )
    sleeps = []
    renewed_leases = []
    recorded = asyncio.Event()
    original_claim = store.claim_due

    async def claim_due(owner_id, limit, lease_seconds):
        claimed = await original_claim(owner_id, limit, lease_seconds)
        # The configuration changes after the claim was issued.
        scheduler.config = _config(lease_seconds=3.0, max_concurrency=1)
        return claimed

    async def renew(job_id, owner_id, lease_seconds):
        renewed_leases.append(lease_seconds)
        return True

    async def fake_sleep(delay):
        sleeps.append(delay)
        if len(sleeps) == 2:
            recorded.set()
            raise asyncio.CancelledError

    store.claim_due = claim_due
    store.renew = renew
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    await scheduler.start()
    try:
        await asyncio.wait_for(recorded.wait(), timeout=1)
    finally:
        await scheduler.stop()

    assert renewed_leases == [3.0]
    assert sleeps == pytest.approx([0.1, 1.0])


@pytest.mark.asyncio
async def test_waiting_jobs_do_not_consume_concurrency():
    store = MemoryLeaseStore([ClaimedJob(1, {"id": 1}), ClaimedJob(2, {"id": 2})])
    started = []
    first_running = asyncio.Event()
    second_running = asyncio.Event()
    gate = asyncio.Event()

    async def execute(job, lease):
        started.append(job.job_id)
        # Both executors must stay alive: an instantly-completing job 2 would
        # race its done-callback against the active_count assertion below.
        if job.job_id == 1:
            first_running.set()
        else:
            second_running.set()
        await gate.wait()

    scheduler = LeaseScheduler(store, execute, _config(max_concurrency=1), owner_id="scheduler-a")
    await scheduler.start()
    await _wait_until(first_running.is_set)

    # With job 1 executing, the single concurrency slot is fully consumed.
    assert scheduler.active_count == 1
    assert 2 not in started

    # Job 1 parks on human input: its slot frees for job 2 without finishing.
    scheduler.mark_waiting(1, waiting=True)
    await _wait_until(second_running.is_set)
    assert scheduler.active_count == 2
    assert scheduler.waiting_count == 1

    gate.set()
    await scheduler.stop()

    # Completion clears the waiting flag even without an explicit reset.
    assert scheduler.waiting_count == 0


@pytest.mark.asyncio
async def test_scheduler_recovers_after_transient_claim_failure():
    store = MemoryLeaseStore([ClaimedJob(1, {"id": 1})])
    store.claim_failures = 1
    executed = asyncio.Event()

    async def execute(job, lease):
        executed.set()

    scheduler = LeaseScheduler(store, execute, _config(max_concurrency=1), owner_id="scheduler-a")
    await scheduler.start()
    await asyncio.wait_for(executed.wait(), timeout=1)
    await scheduler.stop()

    assert len(store.claim_limits) >= 2


@pytest.mark.asyncio
async def test_startup_is_non_blocking_and_retries_recovery():
    store = MemoryLeaseStore([ClaimedJob(1, {"id": 1})])
    store.recover_failures = 1
    executed = asyncio.Event()

    async def execute(job, lease):
        executed.set()

    scheduler = LeaseScheduler(store, execute, _config(max_concurrency=1), owner_id="scheduler-a")
    await scheduler.start()
    await asyncio.wait_for(executed.wait(), timeout=1)
    await scheduler.stop()

    assert store.recover_count == 2


@pytest.mark.asyncio
async def test_stop_is_bounded_and_releases_interrupted_job():
    store = MemoryLeaseStore([ClaimedJob(1, {"id": 1})])
    started = asyncio.Event()
    canceled = asyncio.Event()

    async def execute(job, lease):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            canceled.set()
            raise

    scheduler = LeaseScheduler(
        store,
        execute,
        _config(max_concurrency=1, shutdown_grace_seconds=0.01),
        owner_id="scheduler-a",
    )
    await scheduler.start()
    await asyncio.wait_for(started.wait(), timeout=1)
    await asyncio.wait_for(scheduler.stop(), timeout=0.5)

    assert canceled.is_set()
    assert store.owners == {}


def test_scheduler_config_and_lease_validation():
    with pytest.raises(ValueError, match="must be positive"):
        SchedulerConfig(poll_interval_seconds=0)

    lease = ExecutionLease(job_id=1, owner_id="scheduler-a")
    assert lease.is_valid is True
    lease.lost.set()
    assert lease.is_valid is False


@pytest.mark.asyncio
async def test_scheduler_start_is_idempotent_and_job_failures_release_lease():
    class FailingStore(MemoryLeaseStore):
        async def release(self, job_id, owner_id):
            raise RuntimeError("release failed")

    store = FailingStore([])

    async def fail(job, lease):
        raise RuntimeError("execution failed")

    scheduler = LeaseScheduler(store, fail, _config(), owner_id="scheduler-a")
    await scheduler.start()
    first_loop = scheduler._loop_task
    await scheduler.start()
    assert scheduler._loop_task is first_loop

    await scheduler._run_claimed(ClaimedJob(1, {"id": 1}), 0.09)
    await scheduler.stop()


def test_cron_validation_fallback_rejects_invalid_fields(monkeypatch):
    monkeypatch.setattr(trigger_engine, "croniter", None)

    assert trigger_engine._is_valid_cron_field("", 0, 59) is False
    assert trigger_engine._is_valid_cron_field("*/0", 0, 59) is False
    assert trigger_engine._is_valid_cron_field("x-y", 0, 59) is False
    assert trigger_engine._is_valid_cron_field("10-5", 0, 59) is False
    assert trigger_engine._is_valid_cron_field("*/5", 0, 59) is True
    assert trigger_engine._is_valid_cron_field("10-20/5", 0, 59) is True
    assert trigger_engine._is_valid_cron_field("60", 0, 59) is False
    assert trigger_engine.is_valid_cron_expression("*/5 9-17 * * 1-5") is True
    assert trigger_engine.is_valid_cron_expression("bad cron") is False


def test_croniter_validation_and_match_fail_closed(monkeypatch):
    class WorkingCroniter:
        @staticmethod
        def is_valid(expression):
            return True

        @staticmethod
        def match(expression, value):
            return True

    monkeypatch.setattr(trigger_engine, "croniter", WorkingCroniter)
    value = datetime(2030, 1, 1, 9, 0, tzinfo=timezone.utc)
    assert trigger_engine.is_valid_cron_expression("0 9 * * *") is True
    assert trigger_engine._cron_matches_start("0 9 * * *", value) is True

    class BrokenCroniter:
        @staticmethod
        def is_valid(expression):
            raise RuntimeError("invalid")

        @staticmethod
        def match(expression, value):
            raise RuntimeError("invalid")

    monkeypatch.setattr(trigger_engine, "croniter", BrokenCroniter)
    assert trigger_engine.is_valid_cron_expression("0 9 * * *") is False
    assert trigger_engine._cron_matches_start("0 9 * * *", value) is False


def test_schedule_calculation_rejects_invalid_combinations_and_honors_bounds(monkeypatch):
    monkeypatch.setattr(trigger_engine, "croniter", None)
    naive_start = datetime(2030, 1, 1, 9, 0)
    assert trigger_engine._ensure_aware(naive_start, "UTC").tzinfo is not None

    once = ScheduleSpec(
        mode=ScheduleMode.ONCE,
        rule_type=ScheduleRuleType.AT,
        timezone="UTC",
        start_at=naive_start,
    )
    assert compute_next_fire_at(once, datetime(2030, 1, 1, tzinfo=timezone.utc), 1) is None

    interval = ScheduleSpec(
        mode=ScheduleMode.RECURRING,
        rule_type=ScheduleRuleType.INTERVAL,
        timezone="UTC",
        start_at=naive_start,
        interval_seconds=0,
    )
    with pytest.raises(ValueError, match="interval_seconds"):
        compute_next_fire_at(interval, datetime(2030, 1, 1, tzinfo=timezone.utc), 0)

    interval = ScheduleSpec(
        mode=ScheduleMode.RECURRING,
        rule_type=ScheduleRuleType.INTERVAL,
        timezone="UTC",
        start_at=naive_start,
        interval_seconds=60,
        end_at=datetime(2030, 1, 1, 9, 0),
    )
    assert compute_next_fire_at(interval, datetime(2030, 1, 1, 8, 0), 0) == datetime(
        2030, 1, 1, 9, 0, tzinfo=timezone.utc
    )
    assert compute_next_fire_at(interval, datetime(2030, 1, 1, 9, 1), 0) is None

    invalid_cron = ScheduleSpec(
        mode=ScheduleMode.RECURRING,
        rule_type=ScheduleRuleType.CRON,
        timezone="UTC",
        start_at=naive_start,
        cron_expr="bad cron",
    )
    with pytest.raises(ValueError, match="Invalid cron"):
        compute_next_fire_at(invalid_cron, datetime(2030, 1, 1, tzinfo=timezone.utc), 0)

    unsupported = ScheduleSpec(
        mode=ScheduleMode.RECURRING,
        rule_type=ScheduleRuleType.AT,
        timezone="UTC",
        start_at=naive_start,
    )
    with pytest.raises(ValueError, match="Unsupported schedule combination"):
        compute_next_fire_at(unsupported, datetime(2030, 1, 1, tzinfo=timezone.utc), 0)


def test_fallback_cron_day_rules_and_invalid_expression(monkeypatch):
    monkeypatch.setattr(trigger_engine, "croniter", None)
    month_end = datetime(2030, 1, 31, 9, 0, tzinfo=timezone.utc)

    assert trigger_engine._cron_matches_start("0 9 L * *", month_end) is True
    assert trigger_engine._cron_matches_start("0 9 1 * 4", month_end) is True
    assert trigger_engine._cron_matches_start("bad", month_end) is False
    assert trigger_engine._cron_field_matches("*/3", 9) is True
    assert trigger_engine._cron_field_matches("5-10/2", 9) is True
    assert trigger_engine._cron_weekday_matches("7", datetime(2030, 1, 6, tzinfo=timezone.utc)) is True
    with pytest.raises(ValueError, match="Invalid cron expression"):
        trigger_engine._fallback_next_cron("bad", month_end)
