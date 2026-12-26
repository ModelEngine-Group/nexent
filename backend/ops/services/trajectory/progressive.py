# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Cooperative, checksummed preparation of historical execution snapshots."""

import hashlib
import logging
import threading
import time
from contextlib import contextmanager
from uuid import uuid4

from nexent.monitor.trajectory.bodies import PREFIX
from nexent.monitor.trajectory.io import TrajectoryCorrupt
from nexent.monitor.trajectory.reader import READ_CHECKPOINT, JSONReader, Text, TrajectoryReadBudgetExceeded

from .nodes import DEFERRED_TEXT_ATTRIBUTES, build_node_steps
from .primitives import QueryError

logger = logging.getLogger(__name__)

STEP_BYTES = 4 * 1024 * 1024
_WORKSPACE_BYTES = 16 * 1024 * 1024
_CACHE_BYTES = 4 * (32 * 1024 * 1024 + _WORKSPACE_BYTES)


class _Reader(JSONReader):
    def __init__(self, length, block_size):
        super().__init__(None, length, buffer_size=block_size)
        self.digest = hashlib.sha256()
        self.generation = uuid4().hex
        self.budget = None
        self.nodes = self.metadata = 0

    def workspace(self):
        # Include containers, Text coordinates and the maximum decoded character
        # width. A large array of tiny values can dwarf its preview byte count.
        size = self.values * 512 + self.retained * 4
        if size > _WORKSPACE_BYTES:
            raise TrajectoryReadBudgetExceeded("OTLP workspace exceeded")
        return size

    def _value_steps(self, depth):
        if self.values % 256 == 0:
            self.workspace()
        value = yield from super()._value_steps(depth)
        if isinstance(value, dict) and isinstance(value.get("key"), str) and value["key"] in DEFERRED_TEXT_ATTRIBUTES:
            # Release ordinary previews before a large OTLP batch completes.
            # Recipe headers must survive until body_locations links raw/input.
            encoded = value.get("value")
            text = encoded.get("stringValue") if isinstance(encoded, dict) else None
            if isinstance(text, Text) and text and not text.startswith(PREFIX):
                self.retained -= len(text.encode())
                encoded["stringValue"] = text.without_preview()
        if not depth:
            self.workspace()
        return value

    def _read(self, size, offset):
        self.charge(size=size)
        block = super()._read(size, offset)
        self.digest.update(block)
        return block

    def charge(self, **work):
        self.budget.check(**work)

    def checksum_steps(self):
        while self.pos < self.length:
            block = self._read(min(self.buffer_size, self.length - self.pos), self.pos)
            if not block:
                raise TrajectoryCorrupt("Confirmed trajectory prefix is missing")
            self.pos += len(block)
            if self.pos < self.length:
                yield READ_CHECKPOINT
        yield None


class Preparations:
    """Only opaque references are shared. A cold replica can build its own index."""

    def __init__(self):
        self.pending = {}
        self.active = set()
        self.lock = threading.Lock()

    def expire(self, *, all_entries=False):
        with self.lock:
            now = time.monotonic()
            expired = [k for k, entry in self.pending.items() if all_entries or entry[0] <= now]
            abandoned = [self.pending.pop(key)[-1] for key in expired]
        for steps in abandoned:
            try:
                steps.close()
            except Exception as error:  # noqa: BLE001 - Other independent jobs still need to be released.
                logger.warning("trajectory.index_close_failed exception_type=%s", type(error).__name__)

    @contextmanager
    def _claim(self, job):
        self.expire()
        with self.lock:
            if job in self.active:
                raise QueryError("query_busy", 503, retry_after=2)
            self.active.add(job)
            saved = self.pending.pop(job, None)
        try:
            yield saved
        finally:
            with self.lock:
                self.active.remove(job)

    def _save(self, job, key, reader, steps):
        # Never evict a different active reader just to start the next one.
        size = reader.metadata + reader.workspace() + 256 * 1024
        with self.lock:
            if size + sum(entry[1] for entry in self.pending.values()) > _CACHE_BYTES:
                raise QueryError("query_busy", 503, retry_after=2)
            self.pending[job] = (time.monotonic() + 120, size, key, reader, steps)

    def step(self, archive, fd, run, key, budget, state, resume, *, checksum_only=False):
        job = resume["job"] if resume else uuid4().hex
        previous = resume["processed"] if resume else 0
        size = run["confirmed_bytes"]
        allowance = min(STEP_BYTES, budget.max_bytes)
        if allowance <= 0:
            raise QueryError("query_budget_exceeded", 503, retry_after=2)
        with self._claim(job) as saved:
            if saved is None:
                reader = _Reader(size, min(65536, allowance))
                steps = reader.checksum_steps() if checksum_only else build_node_steps(
                    reader.request_steps(),
                    conversation_id=state["conversation"],
                    complete=run["capture_state"] == "ready",
                    check=reader.charge,
                    defer_previews=True,
                    archived_bodies="body_blocks" in run,
                    run_core_type=run.get("core_type"),
                    compact=True, original=state.get("original", False),
                )
            else:
                _, _, source, reader, steps = saved
                if source != key:
                    raise TrajectoryCorrupt("Published trajectory changed between read steps")
            budget.check(nodes=reader.nodes, retained=reader.metadata)
            reader.fd, reader.budget = fd, budget
            stop = time.monotonic() + budget.seconds * 0.75
            try:
                for result in steps:
                    if result is not READ_CHECKPOINT:
                        archive.confirm(fd, key, reader.digest.hexdigest())
                        return result
                    following = min(reader.buffer_size, size - reader.pos)
                    if budget.used_bytes + following > allowance or time.monotonic() >= stop:
                        budget.check()
                        break
                else:
                    raise TrajectoryCorrupt("Incomplete execution projection")
            finally:
                reader.fd = reader.budget = None
            reader.nodes, reader.metadata = budget.used_nodes, budget.retained
            self._save(job, key, reader, steps)
            progress = {"job": job, "processed": max(previous, reader.pos)}
            if reader.pos <= previous:
                progress.update(catchup_id=reader.generation, catchup_bytes=reader.pos)
            return progress
