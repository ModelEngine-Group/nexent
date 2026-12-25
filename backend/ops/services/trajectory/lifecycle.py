# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Own projection, statistics and maintenance independently of Agent capture."""

from contracts.constants import environment as config
from nexent.core.concurrency import ManagedTaskSpec, ManagedThreadSpec
from nexent.monitor.trajectory.processor import LocalTrajectoryProcessor
from nexent.monitor.trajectory.store import TrajectoryFileStore
from ops.services.trajectory.cleanup_schedule import read_policies
from ops.services.trajectory.dependencies import get_step_index
from ops.services.trajectory.replication import StepReplicaWorker
from ops.services.trajectory.statistics import StatisticsWorker, SummaryWorker
from ops.services.trajectory.step_index import StepIndexWorker

from infrastructure.rdb.trajectory.repository import ExecutionRepository
from infrastructure.redis.trajectory_notifications import PublicationSubscriber


class TrajectoryWorkers:
    def __init__(self):
        self.processor = None
        self.workers = []

    def start(self, manager):
        repository = ExecutionRepository()
        self.processor = create_maintenance_processor(config)
        store = self.processor.store
        self.processor.start(
            manager,
            ManagedThreadSpec(
                task_name="trajectory-maintenance",
                owner=__name__,
                close_hook=self.processor.request_stop,
            ),
        )
        subscriber = PublicationSubscriber(config.REDIS_BACKEND_URL) if config.REDIS_BACKEND_URL else None
        steps = StepIndexWorker(store, repository) if config.TRAJECTORY_STEP_SEARCH_ENABLED else None
        external = get_step_index() if steps is not None else None
        for name, worker in (
            ("trajectory-summary-compensation", SummaryWorker(store, repository, subscriber=subscriber, step_worker=steps)),
            ("trajectory-statistics-refresh", StatisticsWorker(store, repository)),
            ("trajectory-step-index", steps),
            ("trajectory-step-replica", StepReplicaWorker(external) if external is not None else None),
        ):
            if worker is None:
                continue
            self.workers.append(worker)
            execution = manager.register_service(
                ManagedThreadSpec(
                    task_name=name,
                    owner=__name__,
                    close_hook=worker.request_stop,
                ),
                worker.run,
            )
            manager.start_service(execution.execution_id)

    async def stop(self, manager):
        for worker in self.workers:
            worker.request_stop()
        if self.processor is not None:
            self.processor.request_stop()
            await manager.run(
                "control-io",
                ManagedTaskSpec("trajectory-maintenance-shutdown", __name__),
                self.processor.shutdown,
            )


def create_maintenance_processor(settings):
    """Build maintenance without provisioning or accepting captured spans."""
    repository = ExecutionRepository()
    store = TrajectoryFileStore(
        settings.TRAJECTORY_ROOT_DIR,
        authorize=lambda identity: None,
        initialization_guard=repository.initialize,
        expire_callback=repository.expire,
        before_expire=repository.revoke_steps,
        retention_days=settings.TRAJECTORY_RETENTION_DAYS,
        storage_mode=getattr(settings, "TRAJECTORY_STORAGE_MODE", "single_node"),
        initialize_storage=False,
    )
    return LocalTrajectoryProcessor(
        store,
        lambda: None,
        maintenance_store=store,
        cleanup_enabled=settings.TRAJECTORY_CLEANUP_ENABLED,
        cleanup_interval_seconds=settings.TRAJECTORY_CLEANUP_INTERVAL_SECONDS,
        cleanup_policy_provider=read_policies,
    )
