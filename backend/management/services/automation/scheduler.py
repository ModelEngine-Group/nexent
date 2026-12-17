# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Backend adapter for the SDK's durable lease scheduler."""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Hashable

from contracts.automation import ScheduleTrigger
from contracts.constants import environment
from contracts.constants.environment import (
    AGENT_AUTOMATION_ENABLED,
    AGENT_AUTOMATION_LEASE_SECONDS,
    AGENT_AUTOMATION_MAX_CONCURRENT_RUNS,
    AGENT_AUTOMATION_POLL_INTERVAL_SECONDS,
    AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS,
)
from infrastructure.automation_schedule import compute_next_fire_at as compute_next_fire_at
from infrastructure.system_configuration.catalog import SystemConfigurationSnapshot
from infrastructure.system_configuration.runtime import (
    ConfigurationNotReadyError,
    add_configuration_listener,
    get_config_snapshot,
)
from management.db.automation import repository as agent_automation_db
from management.services.agent.runtime_client import _agentos_client
from management.services.automation.runner import agent_automation_runner
from nexent.core.concurrency import run_blocking
from nexent.scheduler import ClaimedJob, ExecutionLease, LeaseScheduler, SchedulerConfig
from nexent.scheduler import (
    is_valid_cron_expression as validate_sdk_cron_expression,
)

logger = logging.getLogger("agent_automation.scheduler")
_MISFIRE_POLICY_SKIP = "SKIP"


def is_valid_cron_expression(expression: str) -> bool:
    return validate_sdk_cron_expression(expression)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def recover_automation_runs() -> dict[str, int]:
    """Recover runs and release leases left behind by the previous scheduler."""
    return {
        "automation_runs": agent_automation_db.recover_orphaned_runs(),
        "automation_locks": agent_automation_db.release_all_task_locks(),
    }


class AgentAutomationLeaseStore:
    """Adapt synchronous PostgreSQL operations to the async scheduler contract."""

    def __init__(self) -> None:
        self.fixed_replicas = False
        self._recovery_time: datetime | None = None
        self._projection_cursor = 0

    def _uses_scoped_recovery(self):
        return (
            not self.fixed_replicas
            and environment.IS_DEPLOYED_BY_KUBERNETES
            and environment.NEXENT_SANDBOX_PROVIDER == "kubernetes"
        )

    async def _refresh_recovery_time(self):
        status = await _agentos_client().recovery_status()
        cutoff = status.restart_cutoff
        if cutoff is not None and (self._recovery_time is None or cutoff > self._recovery_time):
            self._recovery_time = cutoff

    async def recover(self) -> None:
        if self.fixed_replicas:
            self._recovery_time = None
            return
        if self._uses_scoped_recovery():
            await self._refresh_recovery_time()
            return
        recovery_time = _utcnow()
        await run_blocking(
            "automation-recover-runs",
            agent_automation_db.recover_orphaned_runs,
            lane="control-io",
            owner="management",
        )
        await run_blocking(
            "automation-release-locks",
            agent_automation_db.release_all_task_locks,
            lane="control-io",
            owner="management",
        )
        self._recovery_time = recovery_time

    async def claim_due(
        self,
        owner_id: str,
        limit: int,
        lease_seconds: float,
    ) -> list[ClaimedJob[Dict[str, Any]]]:
        if self._uses_scoped_recovery():
            await self._refresh_recovery_time()
        tasks = await run_blocking(
            "automation-claim-due",
            agent_automation_db.claim_due_tasks,
            owner_id,
            limit,
            lease_seconds,
            lane="control-io",
            owner="management",
        )
        runnable_tasks = []
        for task in tasks:
            if await self._skip_claimed_misfire(task, owner_id):
                continue
            runnable_tasks.append(task)
        return [ClaimedJob(job_id=task["task_id"], payload=task) for task in runnable_tasks]

    async def reconcile_pending_projection(self) -> None:
        pending = await run_blocking(
            "automation-pending-projections", agent_automation_db.list_pending_projections,
            self._projection_cursor, 1, lane="control-io", owner="management",
        )
        self._projection_cursor = pending[-1]["run_id"] if pending else 0
        for run in pending:
            try:
                await asyncio.wait_for(agent_automation_runner.recover_prepared_run(run), timeout=30)
            except Exception as exc:
                logger.warning("Deferred automation recovery run_id=%s error=%s", run["run_id"], type(exc).__name__)

    async def _skip_claimed_misfire(self, task: Dict[str, Any], owner_id: str) -> bool:
        """Advance a pre-restart recurring fire without invoking its executor."""
        if self._recovery_time is None or task.get("schedule_mode") != "RECURRING":
            return False

        scheduled_fire_at = task.get("next_fire_at")
        if isinstance(scheduled_fire_at, str):
            scheduled_fire_at = datetime.fromisoformat(scheduled_fire_at.replace("Z", "+00:00"))
        if scheduled_fire_at.tzinfo is None:
            scheduled_fire_at = scheduled_fire_at.replace(tzinfo=timezone.utc)
        if scheduled_fire_at >= self._recovery_time:
            return False

        task_status = "ACTIVE"
        last_error = None
        try:
            trigger = ScheduleTrigger.model_validate(task["schedule_config"])
            next_fire_at = compute_next_fire_at(
                trigger,
                self._recovery_time,
                int(task.get("fire_count") or 0),
            )
            if next_fire_at is None:
                task_status = "COMPLETED"
        except Exception:
            task_status = "PAUSED_BY_SYSTEM"
            last_error = "Invalid schedule configuration during restart recovery."
            next_fire_at = None
            logger.exception(
                "Failed to compute post-restart schedule; pausing task: task_id=%s",
                task["task_id"],
            )

        task_values = {
            "status": task_status,
            "next_fire_at": next_fire_at,
            "misfire_policy": _MISFIRE_POLICY_SKIP,
            "lock_owner": None,
            "lock_until": None,
        }
        if last_error is not None:
            task_values["last_error"] = last_error

        updated = await run_blocking(
            "automation-update-misfire",
            agent_automation_db.update_task_if_lock_owner,
            task["task_id"],
            task["tenant_id"],
            task["user_id"],
            owner_id,
            task_values,
            lane="control-io",
            owner="management",
        )
        if not updated:
            logger.warning(
                "Discarded missed-fire recovery after lease loss: task_id=%s owner=%s",
                task["task_id"],
                owner_id,
            )
        return True

    async def renew(self, job_id: Hashable, owner_id: str, lease_seconds: float) -> bool:
        return await run_blocking(
            "automation-renew-lock",
            agent_automation_db.renew_task_lock,
            int(job_id),
            owner_id,
            lease_seconds,
            lane="control-io",
            owner="management",
        )

    async def release(self, job_id: Hashable, owner_id: str) -> bool:
        return await run_blocking(
            "automation-release-lock",
            agent_automation_db.release_task_lock,
            int(job_id),
            owner_id,
            lane="control-io",
            owner="management",
        )


async def execute_agent_automation(
    job: ClaimedJob[Dict[str, Any]],
    lease: ExecutionLease,
) -> None:
    await agent_automation_runner.execute_task(
        job.payload,
        trigger_type="SCHEDULED",
        lease_owner=lease.owner_id,
    )


class AgentAutomationScheduler:
    """Application lifecycle wrapper around the reusable SDK scheduler."""

    def __init__(self) -> None:
        self._store = AgentAutomationLeaseStore()
        self._recovery_task: asyncio.Task | None = None
        self._unsubscribe_configuration = None
        self._scheduler = LeaseScheduler(
            store=self._store,
            executor=execute_agent_automation,
            config=SchedulerConfig(
                poll_interval_seconds=AGENT_AUTOMATION_POLL_INTERVAL_SECONDS,
                lease_seconds=AGENT_AUTOMATION_LEASE_SECONDS,
                max_concurrency=AGENT_AUTOMATION_MAX_CONCURRENT_RUNS,
                shutdown_grace_seconds=AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS,
            ),
        )

    def _apply_configuration(
        self,
        _previous: SystemConfigurationSnapshot | None,
        current: SystemConfigurationSnapshot,
    ) -> None:
        config = SchedulerConfig(
            poll_interval_seconds=float(
                current.get("AGENT_AUTOMATION_POLL_INTERVAL_SECONDS")
            ),
            lease_seconds=float(current.get("AGENT_AUTOMATION_LEASE_SECONDS")),
            max_concurrency=int(
                current.get("AGENT_AUTOMATION_MAX_CONCURRENT_RUNS")
            ),
            shutdown_grace_seconds=float(
                current.get("AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS")
            ),
        )
        if config != self._scheduler.config:
            self._scheduler.config = config

    def _subscribe_configuration(self) -> None:
        if self._unsubscribe_configuration is not None:
            return
        try:
            unsubscribe = add_configuration_listener(self._apply_configuration)
            self._apply_configuration(None, get_config_snapshot())
        except ConfigurationNotReadyError:
            logger.warning(
                "Automation scheduler started before the configuration snapshot was ready"
            )
            return
        self._unsubscribe_configuration = unsubscribe

    @property
    def instance_id(self) -> str:
        return self._scheduler.owner_id

    @property
    def is_running(self) -> bool:
        return self._scheduler.is_running

    async def start(self, *, fixed_replicas: bool = False) -> None:
        if not self._scheduler.is_running:
            self._store.fixed_replicas = fixed_replicas
        self._subscribe_configuration()
        if AGENT_AUTOMATION_ENABLED:
            await self._scheduler.start()
        else:
            logger.info("Agent automation scheduler disabled")
        # Manual runs and previously admitted work still need reconciliation.
        if self._recovery_task is None:
            self._recovery_task = asyncio.create_task(self._recover_projections(), name="automation-projection-recovery")

    async def _recover_projections(self) -> None:
        while True:
            try:
                await self._store.reconcile_pending_projection()
            except Exception:
                logger.exception("Unable to load pending automation projections")
            await asyncio.sleep(self._scheduler.config.poll_interval_seconds)

    async def stop(self) -> None:
        unsubscribe, self._unsubscribe_configuration = (
            self._unsubscribe_configuration,
            None,
        )
        if unsubscribe is not None:
            unsubscribe()
        if self._recovery_task is not None:
            self._recovery_task.cancel()
            await asyncio.gather(self._recovery_task, return_exceptions=True)
            self._recovery_task = None
        await self._scheduler.stop()


agent_automation_scheduler = AgentAutomationScheduler()
