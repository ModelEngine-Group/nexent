# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Lifespan-owned discovery advances existing intentions without replaying uncertain work."""

import asyncio
import logging
import math
from contextlib import asynccontextmanager
from threading import Event
from time import monotonic
from uuid import uuid4

from contracts.constants import environment
from agentos.errors import (
    RuntimeServiceTimeoutError,
    RuntimeServiceUnavailableError,
    RuntimeUpstreamError,
)
from management.services.knowledge_base.deletion.journal import DeletionPhaseChanged
from management.services.knowledge_base.ingestion.journal import IngestionPhaseChanged
from nexent.core.concurrency import ThreadCapacityExceeded, ThreadQueueTimedOut, run_blocking
from nexent.storage.errors import DeadlineExceeded, InvalidInput, ScopeDenied, Unavailable
from nexent.storage.models import OperationContext, PageRequest, RecordQuery, Sort

from agentos.identity import ServicePrincipal
from infrastructure.storage.knowledge.base_dispatch import base_dispatch_ports
from contracts.constants.constants import DATA_PROCESS_CONCURRENCY
from nexent.core.concurrency.grouped import dispatch_grouped
from infrastructure.storage.knowledge.ingestion import ingestion_dispatch_ports
from infrastructure.rdb.knowledge_base_dispatch import DATASET as BASES
from infrastructure.rdb.knowledge_ingestion_dispatch import DATASET

logger = logging.getLogger(__name__)


class _DiscoveryFailure(Exception):
    """Only a read-only scan may be retried. Never replay worker actions."""


def default_coordinator():
    from management.services.file.knowledge.cleanse_service import (
        KnowledgeCleanseService,
    )
    from management.services.knowledge_base.ingestion.coordinator import (
        IngestionCoordinator,
    )

    from web.client import create_httpx_client
    from web.agentos_client import AgentOSClient

    return IngestionCoordinator(
        KnowledgeCleanseService(
            parser_version=environment.KNOWLEDGE_CLEANSE_PARSER_VERSION
        ),
        AgentOSClient(environment.RUNTIME_SERVICE_URL, create_httpx_client),
    )


def default_deletion_coordinator(coordinator):
    from management.services.knowledge_base.deletion.coordinator import (
        DeletionCoordinator,
    )

    return DeletionCoordinator(coordinator.cleanse, coordinator.client)


def default_base_deletion_coordinator(coordinator):
    from management.services.knowledge_base.base_deletion.coordinator import (
        KnowledgeBaseDeletionCoordinator,
    )

    return KnowledgeBaseDeletionCoordinator(default_deletion_coordinator(coordinator), coordinator.client)


async def dispatch_once(coordinator, *, stop, cursor=None):
    if stop.is_set():
        return 0, cursor
    context = OperationContext(
        "ingestion-discovery-" + uuid4().hex, monotonic() + 10, cancelled=stop
    )

    def discover():
        context.remaining()
        with ingestion_dispatch_ports(context=context) as records:
            return records.query(
                DATASET,
                RecordQuery(order_by=(Sort("file_id"),)),
                PageRequest(limit=100, cursor=cursor),
                context=context,
            )

    try:
        page = await run_blocking(
            "ingestion-discovery",
            discover,
            lane="data-process",
            owner="management.knowledge_base",
        )
    except (ThreadCapacityExceeded, ThreadQueueTimedOut):
        return 0, cursor
    except (Unavailable, DeadlineExceeded) as error:
        raise _DiscoveryFailure(context.operation_id) from error

    async def advance(row):
        operation = OperationContext(
            "ingestion-advance-" + uuid4().hex, monotonic() + 10, cancelled=stop
        )
        try:
            if row['operation'] == 'delete':
                selected = default_deletion_coordinator(coordinator)
            elif row['operation'] == 'ingest':
                selected = coordinator
            else:
                raise InvalidInput()
            await selected.advance(
                row["file_id"],
                ServicePrincipal(row["user_id"], row["tenant_id"]),
                context=operation,
            )
        except (IngestionPhaseChanged, DeletionPhaseChanged):
            return 0
        except Exception as error:
            if row["operation"] == "delete":
                # Keep the durable phase, including any reservation for an uncertain write.
                logger.warning(
                    "knowledge_deletion_dispatch_item_failed file_id=%s exception_type=%s operation_id=%s",
                    row["file_id"], type(error).__name__, operation.operation_id,
                )
            elif (isinstance(error, ScopeDenied)
                  or isinstance(error, RuntimeUpstreamError) and error.status_code == 403):
                # A deletion can fence the base after discovery but before reauthorization.
                logger.warning(
                    "knowledge_ingestion_dispatch_authorization_denied knowledge_id=%s file_id=%s operation_id=%s",
                    row["knowledge_id"], row["file_id"], operation.operation_id,
                )
            elif not (
                isinstance(error, (DeadlineExceeded, RuntimeServiceTimeoutError, RuntimeServiceUnavailableError,
                                   ThreadCapacityExceeded, ThreadQueueTimedOut))
                or isinstance(error, RuntimeUpstreamError) and error.status_code in {502, 503, 504}
            ):
                raise
            return 0
        return 1

    return await dispatch_grouped(
        page.items, advance, key=lambda row: row["knowledge_id"],
        concurrency=DATA_PROCESS_CONCURRENCY, stop=stop,
    ), page.next_cursor


async def dispatch_bases_once(coordinator, *, stop, cursor=None):
    if stop.is_set():
        return 0, cursor
    context = OperationContext('knowledge-base-discovery-' + uuid4().hex, monotonic() + 10, cancelled=stop)

    def discover():
        context.remaining()
        with base_dispatch_ports(context=context) as records:
            return records.query(BASES, RecordQuery(order_by=(Sort('knowledge_id'),)),
                                 PageRequest(limit=100, cursor=cursor), context=context)

    try:
        page = await run_blocking('knowledge-base-discovery', discover,
                                  lane='data-process', owner='management.knowledge_base')
    except (ThreadCapacityExceeded, ThreadQueueTimedOut):
        return 0, cursor
    except (Unavailable, DeadlineExceeded) as error:
        raise _DiscoveryFailure(context.operation_id) from error
    selected = default_base_deletion_coordinator(coordinator) if page.items else None

    async def advance(row):
        operation = OperationContext('knowledge-base-advance-' + uuid4().hex, monotonic() + 10, cancelled=stop)
        try:
            actor = ServicePrincipal(row['user_id'], row['tenant_id'])
            kind = row['cleanup_kind']
            if kind == 'tenant':
                await selected.request_tenant_cleanup(row['index_name'], actor, context=operation)
            elif kind == 'owner':
                await selected.request_owner_cleanup(row['index_name'], row['owner_user_id'], actor,
                                                      purpose=row['purpose'], context=operation)
            elif kind == 'ordinary':
                await selected.resume_request(row['index_name'], row['knowledge_id'], actor, context=operation)
            else:
                raise InvalidInput()
        except Exception as error:
            logger.warning(
                "knowledge_base_cleanup_dispatch_item_failed knowledge_id=%s exception_type=%s operation_id=%s",
                row["knowledge_id"], type(error).__name__, operation.operation_id,
            )
            return 0
        return 1

    return await dispatch_grouped(
        page.items, advance, key=lambda row: row["knowledge_id"],
        concurrency=DATA_PROCESS_CONCURRENCY, stop=stop,
    ), page.next_cursor


async def serve(coordinator, *, stop, poll_seconds=1):
    if (
        type(poll_seconds) not in {int, float}
        or not math.isfinite(poll_seconds)
        or not 0.01 <= poll_seconds <= 30
    ):
        raise InvalidInput()
    async def poll(dispatch):
        cursor = None
        delay = poll_seconds
        while not stop.is_set():
            try:
                _, cursor = await dispatch(coordinator, stop=stop, cursor=cursor)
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

    tasks = [asyncio.create_task(poll(dispatch)) for dispatch in (dispatch_once, dispatch_bases_once)]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _finished(task, stop, started):
    if not task.cancelled() and not stop.is_set():
        error = task.exception()
        logger.warning(
            "knowledge_ingestion_dispatch_failed task=%s exception_type=%s operation_id=%s uptime_ms=%.1f",
            task.get_name(),
            type(error).__name__ if error else "UnexpectedCompletion",
            getattr(error, "operation_id", None),
            (monotonic() - started) * 1000,
        )


@asynccontextmanager
async def ingestion_lifespan(app, *, enabled=None, coordinator=None):
    enabled = (
        environment.MANAGEMENT_FILE_CLEANSE_ENABLED if enabled is None else enabled
    )
    if type(enabled) is not bool:
        raise InvalidInput()
    if not enabled:
        yield
        return
    stop = Event()
    started = monotonic()
    task = asyncio.create_task(
        serve(
            coordinator if coordinator is not None else default_coordinator(), stop=stop
        ),
        name="management-knowledge-ingestion",
    )
    task.add_done_callback(lambda finished: _finished(finished, stop, started))
    app.state.required_background_tasks = (
        *getattr(app.state, "required_background_tasks", ()),
        task,
    )
    try:
        yield
    finally:
        stop.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        app.state.required_background_tasks = tuple(
            item for item in app.state.required_background_tasks if item is not task
        )
