# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Background-only exact statistics, with bounded archive work and complete publication."""

import logging
import threading
import time
from datetime import UTC, datetime

from contracts.constants import environment as config
from contracts.errors.trajectory import QueryError
from nexent.monitor.trajectory.io import TrajectoryCorrupt
from nexent.monitor.trajectory.reader import JSONReader, TrajectoryReadBudgetExceeded
from ops.db.trajectory.catalog import TrajectoryCatalog

from .nodes import build_nodes
from .primitives import Budget
from .projection import model_ttft_samples

logger = logging.getLogger(__name__)

# Whole-store failures and concurrent snapshot changes must still abort publication.
_SKIPPABLE_ARCHIVE_ERRORS = {
    "content_expired",
    "trajectory_corrupt",
    "trajectory_not_found",
    "trajectory_unarchived",
    "query_budget_exceeded",
}


class StatisticsRefresher:
    def __init__(self, store, repository):
        from .projection import Projector

        self.projector = Projector(store, repository)
        self.repository = repository
        # Successful inputs are process-local. A restart rechecks PG without rereading projected files.
        self._published = {}
        self._backfilled_inputs = {}
        self.unchanged = 0

    def start_round(self, tenants):
        self.unchanged = 0
        self._backfilled_inputs.clear()
        active = set(tenants)
        self._published = {
            key: value for key, value in self._published.items()
            if key[0] == "global" or key[1] in active
        }

    def global_inputs(self, tenants, versions):
        """Include this round's committed samples even if the tenant snapshot was not published."""
        return tuple((t, self._backfilled_inputs.get(t, versions.get(t))) for t in tenants)

    def _archive_samples(self, row, check):
        """Verify a single published run without taking its writer lock."""
        owner = {
            "tenant_id": row["tenant_id"],
            "user_id": row["user_id"],
            "conversation_id": str(row["conversation_id"]),
            "agent_id": str(row["agent_id"]) if row["agent_id"] is not None else None,
        }
        run_id = str(row["trajectory_id"])
        archive = self.projector.archive
        meta = archive.manifest(owner)
        run = archive.run(meta, run_id)
        budget = Budget(seconds=30, max_bytes=config.TRAJECTORY_SUMMARY_MAX_BYTES)

        def checked(**kwargs):
            check()
            budget.check(**kwargs)

        expected = {
            "hash": run["confirmed_sha256"],
            "publication": run["publication_no"],
            "cleanup": meta["cleanup_version"],
        }
        with archive.opened(owner, run_id, budget, expected) as (fd, _, confirmed):
            nodes, _, _ = build_nodes(
                JSONReader(fd, confirmed["confirmed_bytes"], check=checked).requests(),
                conversation_id=owner["conversation_id"],
                complete=confirmed["capture_state"] == "ready",
                check=checked,
                defer_previews=True,
            )
        return model_ttft_samples(nodes)

    def _backfill(self, tenant, check, inputs):
        """Only pending tenant rows need files. The global scope consumes the same persisted samples."""
        from ops.db.trajectory import statistics as database

        pending = []
        attempted = skipped = written = 0
        batch = config.TRAJECTORY_TTFT_BACKFILL_BATCH
        sample_count = 0

        def flush():
            nonlocal written, inputs
            count = database.save_samples(tenant, pending)
            written += count
            if count and inputs is not None:
                # Each committed batch dirties the tenant once. Expose it to the global
                # scope immediately, even if a later batch fails. Preserve the member set.
                inputs = (inputs[0] + 1, inputs[1])
                self._backfilled_inputs[tenant] = inputs

        for row in database.archive_rows([tenant], datetime.now(UTC), batch=batch):
            check()
            attempted += 1
            try:
                samples = self._archive_samples(row, check)
            except QueryError as error:
                if error.code not in _SKIPPABLE_ARCHIVE_ERRORS:
                    raise
                reason = error.code
            except (
                TrajectoryCorrupt, TrajectoryReadBudgetExceeded, ValueError, KeyError,
                TypeError, RecursionError, OverflowError,
            ) as error:
                reason = type(error).__name__
            else:
                pending.append({
                    "trajectory_id": row["trajectory_id"],
                    "conversation_id": row["conversation_id"],
                    "user_id": row["user_id"],
                    "update_time": row["update_time"],
                    "samples": samples,
                })
                sample_count += len(samples)
                # Do not retain a page of unusually large model arrays in memory.
                if len(pending) >= batch or sample_count >= 100_000:
                    check()
                    flush()
                    pending = []
                    sample_count = 0
                continue
            skipped += 1
            if skipped <= 3:
                logger.warning(
                    "trajectory.statistics_archive_skipped scope_type=tenant scope_id=%s trajectory_id=%s reason=%s",
                    tenant, row["trajectory_id"], reason,
                )
        check()
        if pending:
            flush()
        if skipped:
            logger.warning("trajectory.statistics_archive_gaps scope_type=tenant scope_id=%s skipped=%d", tenant, skipped)
        return attempted, written, skipped

    def refresh(self, tenants, kind, identity, check=lambda: None, *, inputs=None):
        from ops.db.trajectory import statistics as database

        start = time.monotonic()
        key = (kind, identity)
        previous = self._published.get(key)
        if inputs is not None and previous and previous[0] == inputs and start < previous[1]:
            self.unchanged += 1
            logger.debug("trajectory.statistics_unchanged scope_type=%s scope_id=%s", kind, identity)
            return True
        self._published.pop(key, None)
        with database.scope_lock(kind, identity) as acquired:
            if not acquired:
                return False
            record = database.read_scope(kind, identity)
            if (
                inputs is None and record["complete"]
                and record["source_revision"] == record["computed_revision"]
                and record["next_refresh_at"]
                and record["next_refresh_at"] > datetime.now(UTC)
            ):
                return True
            attempted = written = skipped = 0
            revision = record["source_revision"]
            if kind == "tenant":
                attempted, written, skipped = self._backfill(identity, check, inputs)
                if written:
                    record = database.read_scope(kind, identity)
                    revision = record["source_revision"]
                    if inputs is not None:
                        # Leave concurrent writes visible to the next scheduler pass.
                        inputs = self._backfilled_inputs[identity]
                        revision = min(revision, inputs[0])
            check()
            # Backfill updates the audit timestamp, so take the cutoff after its last commit.
            asof = datetime.now(UTC)
            values = database.duration_statistics(tenants, asof)
            check()
            values.update(database.ttft_statistics(tenants, asof))
            check()
            retry = written != attempted or revision < record["source_revision"]
            published = database.publish(
                kind, identity, tenants, asof, revision, values, retry=retry
            )
            if published and inputs is not None:
                self._published[key] = (inputs, time.monotonic() + (60 if retry else 86400))
            logger.info(
                "trajectory.statistics_refresh scope_type=%s scope_id=%s published=%s elapsed_ms=%d "
                "executions=%d ttft_samples=%d pending_scanned=%d backfilled=%d skipped=%d",
                kind, identity, published, (time.monotonic() - start) * 1000,
                values.get("execution_count", 0), values["ttft_sample_count"], attempted, written, skipped,
            )
            return published


class SummaryWorker:
    """One managed service; scan compensation and refresh without blocking capture."""

    def __init__(self, store, repository, *, subscriber=None, step_worker=None):
        from .projection import Projector

        self.store, self.repository = store, repository
        self.projector = Projector(store, repository, step_worker=step_worker)
        self._subscriber = subscriber
        self._pending = {}
        self._pending_lock = threading.Lock()
        self.store.on_publish = self.notify
        self._iterator = None
        self._next_scan = 0
        self._stopping = False

    def notify(self, identity, trajectory_id):
        key = (identity, trajectory_id)
        with self._pending_lock:
            if key in self._pending:
                return
            if len(self._pending) >= 1000:
                logger.warning("trajectory.summary_queue_full")
                return
            self._pending[key] = None

    def request_stop(self):
        self._stopping = True

    def check(self):
        if self._stopping:
            raise InterruptedError("Trajectory summary worker is stopping")

    def run(self, cancel_event):
        try:
            while not self._stopping and not cancel_event.is_set():
                try:
                    self.tick()
                except Exception as error:  # noqa: BLE001 - Keep background failures retryable and isolate Agent capture.
                    logger.warning(
                        "trajectory.summary_refresh_deferred exception_type=%s",
                        type(error).__name__,
                    )
                cancel_event.wait(0.2)
        finally:
            try:
                if self._subscriber is not None:
                    self._subscriber.close()
            finally:
                if self._iterator is not None:
                    self._iterator.close()

    def tick(self):
        self.check()
        if self._subscriber is not None:
            for identity, trajectory_id in self._subscriber.poll():
                self.notify(identity, trajectory_id)
        with self._pending_lock:
            pending = next(iter(self._pending), None)
            if pending is not None:
                del self._pending[pending]
        if pending is not None:
            identity, trajectory_id = pending
            self._sync(identity, trajectory_id=trajectory_id)
        self.check()
        now = time.monotonic()
        if self._iterator is None and now >= self._next_scan:
            self.repository.placeholders()
            self.repository.compact()
            self._iterator = self.store.identities()
        if self._iterator is not None:
            try:
                identity = next(self._iterator)
            except StopIteration:
                self._iterator = None
                self._next_scan = now + 60
            else:
                self._sync(identity)

    def _sync(self, identity, **options):
        try:
            self.projector.sync(identity, self.check, **options)
        except PermissionError:
            pass
        except Exception as error:  # noqa: BLE001 - A failed projection remains eligible for reconciliation.
            logger.warning(
                "trajectory.summary_sync_deferred exception_type=%s",
                type(error).__name__,
            )


class StatisticsWorker:
    """Refresh independently so a long historical scan never delays new execution projections."""

    def __init__(self, store, repository):
        self.refresher = StatisticsRefresher(store, repository)
        self._stopping = False

    def request_stop(self):
        self._stopping = True

    def check(self):
        if self._stopping:
            raise InterruptedError("Trajectory statistics worker is stopping")

    def run(self, cancel_event):
        from .dependencies import expire_preparations

        while not self._stopping and not cancel_event.is_set():
            try:
                self.tick()
            except Exception as error:  # noqa: BLE001 - Background refresh leaves the last complete result readable.
                logger.warning(
                    "trajectory.statistics_check_deferred exception_type=%s",
                    type(error).__name__,
                )
            # Reuse the existing minute cadence even when there are no active readers.
            try:
                expire_preparations()
            except Exception as error:  # noqa: BLE001 - Temporary read state must not stop statistics.
                logger.warning("trajectory.index_expiry_deferred exception_type=%s", type(error).__name__)
            cancel_event.wait(60)

    def tick(self):
        from ops.db.trajectory.statistics import scope_inputs
        from ops.services.trajectory.access import Actor

        started = time.monotonic()
        failed = deferred = 0
        tenants = TrajectoryCatalog().tenants(Actor("trajectory", "", "SU"))
        self.refresher.start_round(tenants)
        versions = scope_inputs(tenants)
        for kind, identity, scope in [("tenant", t, [t]) for t in tenants] + [
            ("global", "global", tenants)
        ]:
            self.check()
            try:
                inputs = (
                    self.refresher.global_inputs(tenants, versions)
                    if kind == "global" else versions.get(identity, (0, None))
                )
                if not self.refresher.refresh(scope, kind, identity, self.check, inputs=inputs):
                    deferred += 1
            except Exception as error:  # noqa: BLE001 - Retry the failed scope without hiding other scopes.
                failed += 1
                logger.warning(
                    "trajectory.statistics_refresh_deferred scope_type=%s scope_id=%s exception_type=%s reason=%s",
                    kind,
                    identity,
                    type(error).__name__,
                    error.code if isinstance(error, QueryError) else "refresh_failed",
                )

        logger.info(
            "trajectory.statistics_round elapsed_ms=%d scopes=%d unchanged=%d deferred=%d failed=%d",
            (time.monotonic() - started) * 1000, len(tenants) + 1, self.refresher.unchanged, deferred, failed,
        )
