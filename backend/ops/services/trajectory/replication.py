# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Synchronize replaceable candidate indexes without blocking trajectory publication."""

import hashlib
import logging
import threading

from ops.db.trajectory.replication import claim, documents, finish, release

from infrastructure.trajectory_index import IndexUnavailable, StepIndex

logger = logging.getLogger(__name__)


def target_id(provider: StepIndex, *, create: bool = False) -> str:
    generation = provider.generation(create=create)
    if not isinstance(generation, str) or not generation.strip():
        raise IndexUnavailable("Missing physical step index identity")
    provider_type = type(provider)
    identifier = f"{provider_type.__module__}.{provider_type.__qualname__}:{generation}"
    return hashlib.sha256(identifier.encode()).hexdigest()


class StepReplicaWorker:
    """A bounded database scan covers existing rows, missed deliveries, and deletions."""

    def __init__(self, provider: StepIndex):
        self.provider = provider
        self._stopping = threading.Event()

    def request_stop(self):
        self._stopping.set()

    def run(self, cancel_event):
        while not self._stopping.is_set() and not cancel_event.is_set():
            try:
                processed = self.tick()
            except Exception as exc:  # noqa: BLE001 - Provider or DB outages must not stop reconciliation.
                logger.warning("trajectory.replica_unavailable exception_type=%s", type(exc).__name__)
                processed = 0
            self._stopping.wait(0.1 if processed else 5)

    def tick(self):
        if self._stopping.is_set():
            return 0
        target = target_id(self.provider, create=True)
        processed = 0
        for job in claim(target):
            if self._stopping.is_set():
                release(job)
                break
            try:
                if job.removing:
                    self.provider.delete(job.key)
                else:
                    batch = documents(job)
                    if not batch:
                        release(job)
                        continue
                    self.provider.upsert(job.key, batch)
                if target_id(self.provider) != target:
                    release(job)
                    break
                finish(job)
                processed += 1
            except Exception as exc:  # noqa: BLE001 - Failed or interrupted leases remain retryable.
                logger.warning("trajectory.replica_deferred exception_type=%s", type(exc).__name__)
                release(job)
        return processed
