# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Reconcile persistent cancellation and ownership for this Runtime's active runs."""

import asyncio
import logging

from sqlalchemy.exc import SQLAlchemyError

from contracts.constants.environment import RUNTIME_CANCEL_POLL_INTERVAL_SECONDS
from infrastructure.rdb.agent_execution import LEASE_SECONDS, RunIdentity, active_execution_leases
from nexent.core.concurrency import run_blocking
from nexent.core.concurrency.errors import ThreadManagerError

logger = logging.getLogger(__name__)


class PreparedRunStops:
    """Share one ledger read across the runs on a Runtime event loop."""

    def __init__(self, read_leases, interval):
        self._read_leases = read_leases
        self._interval = interval
        self._waiters: dict[RunIdentity, tuple[asyncio.Event, asyncio.Timeout]] = {}
        self._new: set[RunIdentity] = set()
        self._poller: asyncio.Task | None = None
        self._changed: asyncio.Event | None = None

    def notify(self, identity: RunIdentity):
        waiter = self._waiters.get(identity)
        if waiter is not None:
            waiter[0].set()

    async def wait(self, identity: RunIdentity, stopped: asyncio.Event | None = None):
        if identity in self._waiters:
            raise RuntimeError("Stop monitor is already watching this execution")
        if stopped is None:
            stopped = asyncio.Event()
        async with asyncio.timeout(LEASE_SECONDS) as lease:
            self._waiters[identity] = (stopped, lease)
            self._new.add(identity)
            if self._poller is None or self._poller.done():
                self._changed = asyncio.Event()
                self._poller = asyncio.create_task(self._poll(), name="agentos-prepared-stop-check")
            else:
                self._changed.set()
            try:
                await stopped.wait()
            finally:
                del self._waiters[identity]
                self._new.discard(identity)
                if not self._waiters:
                    # Let any in-flight SQL finish before a later wave starts another query.
                    self._changed.set()

    async def close(self):
        for event, _lease in self._waiters.values():
            event.set()
        if self._poller is not None and not self._poller.done():
            self._poller.cancel()
            await asyncio.gather(self._poller, return_exceptions=True)

    async def _poll(self):
        loop = asyncio.get_running_loop()
        next_sweep = 0
        while self._waiters:
            self._changed.clear()
            started = loop.time()
            if started >= next_sweep:
                batch = self._waiters.copy()
                next_sweep = started + min(self._interval, LEASE_SECONDS / 2)
            else:
                # A stop might have committed before local registration. Check new arrivals
                # immediately without rechecking all of the already-confirmed runs.
                batch = {run: self._waiters[run] for run in self._new}
            self._new.clear()
            if batch:
                await self._check(batch, started)
            if self._waiters:
                try:
                    async with asyncio.timeout_at(next_sweep):
                        await self._changed.wait()
                except TimeoutError:
                    pass

    async def _check(self, batch, started):
        try:
            remaining = await self._read_leases(tuple(batch))
        except (SQLAlchemyError, ThreadManagerError, OSError) as exc:
            # Each waiter keeps its last verified lease deadline even if a read stalls.
            logger.warning("Prepared run stop check will retry (%s)", type(exc).__name__)
            return
        for identity, waiter in batch.items():
            if self._waiters.get(identity) is not waiter:
                continue
            event, lease = waiter
            if identity not in remaining:
                event.set()
            elif not lease.expired():
                # Start timing before the query to avoid extending a lease by transit time.
                lease.reschedule(started + remaining[identity])


async def _read_leases(identities):
    return await run_blocking(
        "agentos-prepared-stop-check", active_execution_leases, identities, lane="control-io", owner="runtime",
    )


prepared_run_stops = PreparedRunStops(_read_leases, RUNTIME_CANCEL_POLL_INTERVAL_SECONDS)
