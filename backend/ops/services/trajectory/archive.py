# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Open only authorized, published and checksum-confirmed OTLP prefixes."""

from __future__ import annotations

import logging
import os
from contextlib import contextmanager, nullcontext

from nexent.monitor.trajectory.io import (
    TrajectoryConflict,
    TrajectoryCorrupt,
    prefix_hash,
)
from nexent.monitor.trajectory.sources import (
    unverified_sources,
    verified_sources,
)
from nexent.monitor.trajectory.store import CaptureIdentity, uuid_string

from .cache import ByteCache
from .primitives import QueryError, fingerprint

logger = logging.getLogger(__name__)


def identity(row):
    return CaptureIdentity(
        row["tenant_id"], row["user_id"], row["conversation_id"], row.get("agent_id")
    )


def storage_error(error):
    if isinstance(error, TrajectoryCorrupt):
        return QueryError("trajectory_corrupt", 503)
    if isinstance(error, PermissionError):
        return QueryError("trajectory_not_found", 404)
    if isinstance(error, TrajectoryConflict):
        message = str(error)
        if "ownership differs" in message.lower():
            return QueryError("trajectory_not_found", 404)
        return QueryError(
            "lookup_unavailable" if "budget" in message else "storage_busy",
            503,
            retry_after=2,
        )
    return QueryError("storage_unavailable", 503, retry_after=2)


class Archive:
    def __init__(self, store, *, source_query=None):
        self.store = store
        self.source_query = source_query
        self._checksums = ByteCache(1024 * 1024, ttl=60)

    def body_directory(self, row, run):
        if "body_blocks" in run:
            return self.store._session(identity(row), read_only=True)
        return nullcontext()

    def _verify(self, fd, run):
        self.verify_file(fd, run["confirmed_bytes"], run["confirmed_sha256"])

    @staticmethod
    def file_key(fd, size, checksum):
        info = os.fstat(fd)
        if info.st_size != size:
            raise TrajectoryCorrupt("Published trajectory size differs")
        return (
            info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns, checksum,
        )

    def confirm(self, fd, key, digest):
        if digest != key[-1] or self.file_key(fd, key[2], key[-1]) != key:
            raise TrajectoryCorrupt("Published trajectory checksum or file identity differs")
        self._checksums.put(key, True, 512)

    def verify_file(self, fd, size, checksum, *, check=None):
        """Reuse verification only while the pinned regular file is unchanged."""
        key = self.file_key(fd, size, checksum)
        if self._checksums.get(key) is None:
            self.confirm(fd, key, prefix_hash(fd, size, check=check).hexdigest())

    def manifest(self, row):
        meta = self._manifest(row)
        if (
            meta is not None
            and meta.get("source_coverage_version") == 1
            and self.source_query is not None
        ):
            try:
                meta.update(
                    verified_sources(meta, self.source_query(identity(row), None))
                )
            except Exception as error:  # noqa: BLE001 - Unknown source coverage does not hide readable archives.
                meta.update(unverified_sources(meta))
                logger.warning(
                    "trajectory.source_verification_failed exception_type=%s",
                    type(error).__name__,
                )
        return meta

    def _manifest(self, row):
        try:
            with self.store._session(identity(row), read_only=True) as directory:
                return directory.read_json("meta.json")
        except FileNotFoundError:
            # Verify the root separately; a lost mount is never reported as uncaptured.
            try:
                with self.store._root():
                    return None
            except (OSError, TrajectoryConflict, TrajectoryCorrupt) as error:
                raise storage_error(error) from error
        except (OSError, TrajectoryConflict, TrajectoryCorrupt) as error:
            raise storage_error(error) from error

    def available(self, run):
        if run.get("cleanup_reason") or run["capture_state"] == "expired":
            return "expired"
        if run["capture_state"] == "corrupt":
            return "corrupt"
        if run.get("publication_no") is None:
            return "unarchived"
        return "partial" if run["capture_state"] == "incomplete" else "available"

    def run(self, meta, run_id, expected=None):
        uuid_string(run_id)
        run = (
            next((r for r in meta["runs"] if r["trajectory_id"] == run_id), None)
            if meta
            else None
        )
        if not run:
            raise QueryError("trajectory_not_found", 404)
        state = self.available(run)
        if state == "expired":
            raise QueryError("content_expired", 410)
        if expected and (
            meta["cleanup_version"] != expected["cleanup"]
            or run.get("publication_no", 0) is None
            or run["publication_no"] > expected["publication"]
            or run["confirmed_sha256"] != expected["hash"]
        ):
            raise QueryError("snapshot_reset", 409)
        if state == "corrupt":
            raise QueryError("trajectory_corrupt", 503)
        if state == "unarchived":
            raise QueryError("trajectory_unarchived", 409)
        return run

    @contextmanager
    def opened(self, row, run_id, budget, expected=None):
        with self._pinned(row, run_id, expected) as (fd, meta, run):
            size = run["confirmed_bytes"]
            budget.check(size=size)
            self._verify(fd, run)
            yield fd, meta, run
            budget.check(size=size)
            self._verify(fd, run)

    @contextmanager
    def inspection(self, row, run_id, budget, expected, *, prepare=None, content=False):
        """Charge interactive reads once and pin the file throughout rendering.

        Only a preparation step may inspect an unverified prefix. Such a step can
        return progress but must finish verification before publishing any nodes.
        """
        with self._pinned(row, run_id, expected) as (fd, meta, run):
            size, checksum = run["confirmed_bytes"], run["confirmed_sha256"]
            key = self.file_key(fd, size, checksum)
            stamp = fingerprint(key)
            budget.check()
            result = None
            if prepare is None:
                if expected.get("file_stamp") != stamp:
                    self.verify_file(fd, size, checksum, check=budget.check)
            elif not content or (
                expected.get("file_stamp") != stamp and self._checksums.get(key) is None
            ):
                result = prepare(fd, run, key)
            yield fd, meta, {**run, "file_stamp": stamp}, result
            budget.check()
            if self.file_key(fd, size, checksum) != key:
                # Unlinking a pinned file also changes ctime. Preserve the cleanup
                # result before treating an unexplained change as corruption.
                self.run(self.manifest(row), run_id, expected)
                raise TrajectoryCorrupt("Published trajectory changed during inspection")

    @contextmanager
    def _pinned(self, row, run_id, expected):
        fd = None
        try:
            with self.store._session(identity(row), read_only=True) as directory:
                meta = directory.read_json("meta.json")
                run = self.run(meta, run_id, expected)
                fd = directory.open(f"{run_id}.otlp.jsonl", os.O_RDONLY)
            yield fd, meta, run
        except FileNotFoundError as error:
            if fd is not None:
                current = self.manifest(row)
                if current is None or current["cleanup_version"] != meta["cleanup_version"]:
                    raise QueryError("snapshot_reset", 409) from error
            raise QueryError("trajectory_corrupt", 503) from error
        except (OSError, TrajectoryConflict, TrajectoryCorrupt) as error:
            raise storage_error(error) from error
        finally:
            if fd is not None:
                os.close(fd)
