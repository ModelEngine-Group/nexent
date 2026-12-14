# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Wire the Runtime archive writer and execution observer with shared persistence."""

import logging
from functools import partial

from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from contracts.constants import environment
from infrastructure.rdb.trajectory.repository import ExecutionRepository
from infrastructure.trace.trajectory_notifications import publish
from infrastructure.trace.trajectory_runtime import create_local_processor
from infrastructure.trace.trajectory_store import CaptureIdentity
from nexent.monitor import get_agent_monitoring_context

logger = logging.getLogger(__name__)


def notify_projected_reply(turn):
    """The archive notification may have arrived while the assistant was still streaming."""
    reference = turn.reference
    try:
        row = ExecutionRepository.latest_for_run(reference.conversation_id, turn.user_id, reference.run_id)
        if row:
            identity = CaptureIdentity(turn.tenant_id, turn.user_id, str(reference.conversation_id),
                                       str(row.agent_id) if row.agent_id is not None else None)
            publish(environment.REDIS_BACKEND_URL, identity, row.trajectory_id)
    except (RedisError, SQLAlchemyError, ValueError) as exc:
        logger.warning("Projected reply notification unavailable exception_type=%s", type(exc).__name__)


def configure_runtime_trajectory():
    repository = ExecutionRepository()
    processor = create_local_processor(environment, get_agent_monitoring_context, repository=repository)
    if processor is None:
        return None
    from infrastructure.trace import bootstrap
    from infrastructure.trace.trajectory_execution import execution_observer

    if environment.REDIS_BACKEND_URL:
        processor.store.on_publish = partial(publish, environment.REDIS_BACKEND_URL)
    observer = execution_observer(
        capturing=environment.LOCAL_FILE_MONITORING_ENABLED,
        store=processor.store,
        repository=repository,
    )
    bootstrap.configure_trajectory(processor, observer)
    return processor
