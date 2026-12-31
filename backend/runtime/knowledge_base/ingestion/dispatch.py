# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Lifespan-owned consumption of durable queued uploads without retry or restart."""

import asyncio
import logging
import math
from contextlib import asynccontextmanager
from threading import Event
from time import monotonic
from uuid import uuid4

from agentos.knowledge.protocol import KnowledgeJobLookup
from agentos.errors import RuntimeUpstreamError
from nexent.core.concurrency import ThreadCapacityExceeded, ThreadQueueTimedOut, run_blocking
from nexent.storage.errors import DeadlineExceeded, InvalidInput, OperationCancelled, ScopeDenied, Unavailable
from nexent.storage.models import OperationContext, PageRequest, RecordQuery, Sort

from agentos.identity import ServicePrincipal
from contracts.constants.constants import DATA_PROCESS_CONCURRENCY
from nexent.core.concurrency.grouped import dispatch_grouped
from runtime.knowledge_base.ports.resources import knowledge_dispatch_ports
from infrastructure.rdb.knowledge_dispatch import DATASET

logger = logging.getLogger(__name__)


class _DiscoveryFailure(Exception):
    """Only a read-only scan may be retried. Never replay worker actions."""


def _owner(owner_id):
    if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 100:
        raise InvalidInput()


async def dispatch_once(workers, *, owner_id, stop):
    count, _ = await _dispatch_page(workers, owner_id=owner_id, stop=stop, cursor=None)
    return count


async def _dispatch_page(workers, *, owner_id, stop, cursor):
    _owner(owner_id)
    if stop.is_set():
        return 0, cursor
    context = OperationContext("knowledge-discovery-" + uuid4().hex, monotonic() + 10, cancelled=stop)

    def discover():
        context.remaining()
        with knowledge_dispatch_ports(context=context) as records:
            return records.query(
                DATASET, RecordQuery(order_by=(Sort("create_time"),)),
                PageRequest(limit=100, cursor=cursor), context=context,
            )

    try:
        page = await run_blocking(
            "knowledge-discovery", discover, lane="data-process", owner="runtime.knowledge_base",
        )
    except (ThreadCapacityExceeded, ThreadQueueTimedOut):
        return 0, cursor
    except (Unavailable, DeadlineExceeded) as error:
        raise _DiscoveryFailure(context.operation_id) from error

    async def process(row):
        actor = ServicePrincipal(row["user_id"], row["tenant_id"])
        worker = workers[row["operation"]]
        lookup = KnowledgeJobLookup(**{name: row[name] for name in (
            "job_id", "knowledge_id", "file_id", "file_version",
        )})
        try:
            await worker.process(
                lookup, actor, owner_id=owner_id,
                context=OperationContext(
                    "knowledge-job-" + uuid4().hex,
                    monotonic() + worker.operation_seconds, cancelled=stop,
                ),
            )
        except Exception as error:
            if row["operation"] != "delete" and not (
                isinstance(error, (ThreadCapacityExceeded, ThreadQueueTimedOut, OperationCancelled, ScopeDenied))
                or isinstance(error, RuntimeUpstreamError) and error.status_code == 403
            ):
                raise
            logger.warning(
                "knowledge_%s_dispatch_job_failed job_id=%s exception_type=%s",
                row["operation"], lookup.job_id, type(error).__name__,
            )
            return 0
        return 1

    return await dispatch_grouped(
        page.items, process, key=lambda row: row["knowledge_id"],
        concurrency=DATA_PROCESS_CONCURRENCY, stop=stop,
    ), page.next_cursor


async def serve(workers, *, owner_id, stop, poll_seconds=1):
    _owner(owner_id)
    if (type(poll_seconds) not in {int, float} or not math.isfinite(poll_seconds)
            or not 0.01 <= poll_seconds <= 30):
        raise InvalidInput()
    cursor = None
    delay = poll_seconds
    while not stop.is_set():
        try:
            _, cursor = await _dispatch_page(workers, owner_id=owner_id, stop=stop, cursor=cursor)
        except _DiscoveryFailure as error:
            logger.warning(
                "knowledge_discovery_retry operation_id=%s exception_type=%s delay_seconds=%s",
                error, type(error.__cause__).__name__, delay,
            )
            if not stop.is_set():
                await asyncio.sleep(delay)
            delay = min(30, delay * 2)
        else:
            delay = poll_seconds
            if not stop.is_set():
                await asyncio.sleep(delay)


def default_workers():
    from contracts.constants import environment
    from runtime.knowledge_base.composition import default_service
    from runtime.knowledge_base.files.deletion import KnowledgeDeleteWorker
    from runtime.knowledge_base.ingestion.worker import KnowledgeUploadWorker

    service = default_service()
    return {"upload": KnowledgeUploadWorker(
        service.client, service.models,
        max_artifact_bytes=environment.MAX_KNOWLEDGE_FILE_SIZE_BYTES,
        max_source_bytes=environment.MAX_KNOWLEDGE_FILE_SIZE_BYTES,
        operation_seconds=environment.MAX_TIMEOUT,
    ), "delete": KnowledgeDeleteWorker(service.client, operation_seconds=environment.MAX_TIMEOUT)}


def _finished(task, stop):
    if not task.cancelled() and not stop.is_set():
        error = task.exception()
        logger.warning("knowledge_dispatch_failed exception_type=%s",
                       type(error).__name__ if error else "UnexpectedCompletion")


@asynccontextmanager
async def knowledge_lifespan(app, *, workers=None):
    stop = Event()
    task = asyncio.create_task(
        serve(workers if workers is not None else default_workers(), owner_id="knowledge-" + uuid4().hex, stop=stop),
        name="runtime-knowledge-dispatch",
    )
    task.add_done_callback(lambda finished: _finished(finished, stop))
    app.state.required_background_tasks = (*getattr(app.state, "required_background_tasks", ()), task)
    try:
        yield
    finally:
        stop.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        app.state.required_background_tasks = tuple(
            item for item in app.state.required_background_tasks if item is not task
        )
