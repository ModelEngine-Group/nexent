# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Join independently completed chat projection and native archive notifications in Management."""

import asyncio
import logging
from contextlib import asynccontextmanager

from contracts.constants import environment
from contracts.errors.exceptions import AppException
from infrastructure.redis.trajectory_notifications import PublicationSubscriber
from management.db.conversation.trace_source import eligible_source
from nexent.core.concurrency import run_blocking

logger = logging.getLogger(__name__)
_pending: set[asyncio.Task] = set()


async def _analyze(user_id, tenant_id, *, source=None, **reference):
    try:
        if source is None:
            source = await run_blocking(
                "online-evolution-source", eligible_source, user_id, tenant_id,
                lane="control-io", owner="management", **reference,
            )
        if source is not None:
            from management.services.evolution.online import analyze_automatic

            await analyze_automatic(source, user_id, tenant_id)
    except AppException as exc:
        # Either projection or publication can arrive first. An absent counterpart isn't an error.
        logger.debug("Automatic analysis skipped status=%s", exc.http_status)
    except Exception as exc:
        logger.warning("Automatic analysis unavailable exception_type=%s", type(exc).__name__)


def _schedule(user_id, tenant_id, **reference):
    if environment.TRAJECTORY_READ_ENABLED:
        task = asyncio.create_task(_analyze(user_id, tenant_id, **reference))
        _pending.add(task)
        task.add_done_callback(_pending.discard)


def notify_reply(source, user_id, tenant_id):
    _schedule(user_id, tenant_id, source=source)


def notify_run(run_id, user_id, tenant_id):
    _schedule(user_id, tenant_id, run_id=run_id)


async def _on_publication():
    subscriber = PublicationSubscriber(environment.REDIS_BACKEND_URL)
    try:
        while True:
            publications = await run_blocking(
                "online-evolution-publications", subscriber.poll, lane="control-io", owner="management",
            )
            for identity, trajectory_id in publications:
                _schedule(identity.owner_user_id, identity.tenant_id, trajectory_id=trajectory_id)
            await asyncio.sleep(1)
    finally:
        subscriber.close()


@asynccontextmanager
async def reply_lifespan():
    listener = None
    if environment.TRAJECTORY_READ_ENABLED and environment.REDIS_BACKEND_URL:
        listener = asyncio.create_task(_on_publication())
    try:
        yield
    finally:
        tasks = [*_pending]
        if listener:
            tasks.append(listener)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
