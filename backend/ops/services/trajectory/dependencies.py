# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Construct the read service independently of telemetry capture enablement."""

import threading

from contracts.constants import environment as config

from .index_providers import create_step_index
from .primitives import QueryError, ReferenceStore

_lock = threading.RLock()
_service = None
_cache_client = None
_step_index = None


def get_step_index():
    """Share the provider across the query lane and the managed replication worker."""
    global _step_index
    with _lock:
        if _step_index is None:
            _step_index = create_step_index(config)
        return _step_index


def get_service():
    if not config.TRAJECTORY_READ_ENABLED:
        raise QueryError("trajectory_read_disabled", 404)
    global _service, _cache_client
    with _lock:
        if _service is None:
            from nexent.monitor.trajectory.io import (
                TrajectoryConflict,
                TrajectoryCorrupt,
            )
            from nexent.monitor.trajectory.store import (
                TrajectoryFileStore,
            )
            from ops.db.trajectory.catalog import TrajectoryCatalog
            from ops.db.trajectory.queries import ExecutionCatalog

            from infrastructure.rdb.trajectory.capture import capture_sources
            from infrastructure.rdb.trajectory.repository import ExecutionRepository

            from .archive import storage_error
            from .inspection import TrajectoryService
            from .redis_cache import shared_reference_cache

            step_index = get_step_index()
            client, reference_cache = shared_reference_cache(config.REDIS_BACKEND_URL)
            try:
                references = ReferenceStore(cache=reference_cache)
                catalog = TrajectoryCatalog()
                store = TrajectoryFileStore(
                    config.TRAJECTORY_ROOT_DIR,
                    authorize=lambda identity: catalog.resolve(
                        [identity.tenant_id],
                        identity.conversation_id,
                        target_user_id=identity.owner_user_id,
                    ),
                    initialization_guard=ExecutionRepository().initialize,
                    expire_callback=ExecutionRepository().expire,
                    before_expire=ExecutionRepository().revoke_steps,
                    retention_days=config.TRAJECTORY_RETENTION_DAYS,
                    storage_mode=config.TRAJECTORY_STORAGE_MODE,
                    initialize_storage=False,
                )
            except ValueError as error:
                client.close()
                raise QueryError("trajectory_configuration_invalid", 503) from error
            except (OSError, TrajectoryConflict, TrajectoryCorrupt) as error:
                client.close()
                raise storage_error(error) from error
            _cache_client = client
            _service = TrajectoryService(
                store,
                catalog,
                references,
                max_bytes=config.TRAJECTORY_QUERY_MAX_BYTES,
                max_candidates=config.TRAJECTORY_QUERY_MAX_CANDIDATES,
                source_query=capture_sources,
                execution_catalog=ExecutionCatalog(),
                step_index=step_index,
            )
    return _service


def expire_preparations():
    """Sweep abandoned jobs and completed indexes without initializing the read service."""
    with _lock:
        service = _service
    if service is not None:
        service.preparations.expire()
        service.summaries.expire()


def reset_service():
    """Release process-local clients after all managed workers and readers have stopped."""
    global _service, _cache_client, _step_index
    with _lock:
        if _service is not None:
            _service.preparations.expire(all_entries=True)
            _service.summaries.expire(all_entries=True)
        _service = None
        index, _step_index = _step_index, None
        cache, _cache_client = _cache_client, None
    try:
        if cache is not None:
            cache.close()
    finally:
        if index is not None:
            index.close()
