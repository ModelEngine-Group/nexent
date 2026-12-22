# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Backend wiring for trusted trajectory capture and its managed I/O service."""

from __future__ import annotations


from contracts.system.trajectory import trajectory_storage_enabled


def create_local_processor(config, metadata_provider, *, repository=None):
    """Keep environment reads in the backend configuration module."""
    if not trajectory_storage_enabled(config):
        return None
    from infrastructure.rdb.trajectory.capture import authorize_capture, capture_sources
    from infrastructure.rdb.trajectory.repository import ExecutionRepository

    from nexent.monitor.trajectory.processor import LocalTrajectoryProcessor
    from nexent.monitor.trajectory.store import TrajectoryFileStore

    if repository is None:
        repository = ExecutionRepository()
    store = TrajectoryFileStore(
        config.TRAJECTORY_ROOT_DIR,
        authorize=authorize_capture,
        initialization_guard=repository.initialize,
        expire_callback=repository.expire,
        retention_days=config.TRAJECTORY_RETENTION_DAYS,
        source_query=capture_sources,
        storage_mode=getattr(config, "TRAJECTORY_STORAGE_MODE", "single_node"),
    )
    return LocalTrajectoryProcessor(
        store,
        metadata_provider,
        flush_interval_ms=config.TRAJECTORY_FLUSH_INTERVAL_MS,
        flush_bytes=config.TRAJECTORY_FLUSH_BYTES,
        queue_max_bytes=config.TRAJECTORY_QUEUE_MAX_BYTES,
        run_queue_max_bytes=config.TRAJECTORY_RUN_QUEUE_MAX_BYTES,
        cleanup_interval_seconds=config.TRAJECTORY_CLEANUP_INTERVAL_SECONDS,
    )
