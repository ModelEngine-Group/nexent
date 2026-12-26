# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Keep small projections in memory and spill larger ones to a private temporary database."""

import json
import sqlite3
import threading
import weakref
import zlib
from contextlib import contextmanager

from nexent.monitor.trajectory.bodies import ArchivedText
from nexent.monitor.trajectory.reader import Text

from .primitives import QueryError

MEMORY_SPANS = 2048
_MEMORY_BYTES = 4 * 1024 * 1024
_MAX_PAGES = 65536
_OPEN_INDEXES = threading.BoundedSemaphore(8)


def _pack(value):
    # Tag arrays structurally so an archive array can never impersonate a Text.
    if isinstance(value, list):
        return [[_pack(item) for item in value]]
    if isinstance(value, dict):
        return {key: _pack(item) for key, item in value.items()}
    if isinstance(value, Text):
        data = [str(value), value.start, value.end, value.byte_count, value.char_count, value.digest]
        if isinstance(value, ArchivedText):
            data.append(_pack(value.linked))
        return data
    return value


def _unpack(value):
    if isinstance(value, dict):
        return {key: _unpack(item) for key, item in value.items()}
    if not isinstance(value, list):
        return value
    if len(value) == 1:
        return [_unpack(item) for item in value[0]]
    preview, start, end, byte_count, char_count, digest, *linked = value
    # Only the already-validated coordinates go into the index, never recipe text.
    cls = ArchivedText if linked else Text
    result = Text.__new__(cls, preview, start=start, end=end, byte_count=byte_count, char_count=char_count, digest=digest)
    if linked:
        result.linked = _unpack(linked[0])
    return result


def _encode(value):
    return json.dumps(_pack(value), ensure_ascii=False, separators=(",", ":")).encode()


def encode(value):
    return zlib.compress(_encode(value), level=1)


def decode(packed):
    try:
        return _unpack(json.loads(zlib.decompress(packed)))
    except (zlib.error, ValueError, TypeError, RecursionError, IndexError) as error:
        raise QueryError("storage_unavailable", 503, retry_after=2) from error


@contextmanager
def index_errors():
    try:
        yield
    except sqlite3.Error as error:
        code = "query_budget_exceeded" if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL else "storage_unavailable"
        raise QueryError(code, 503, retry_after=2) from error


def _close(connection):
    try:
        connection.close()
    finally:
        _OPEN_INDEXES.release()


class TemporaryIndex:
    """SQLite owns the unnamed file. The last reader releases it even after cache eviction."""

    def __init__(self):
        if not _OPEN_INDEXES.acquire(blocking=False):
            raise QueryError("query_busy", 503, retry_after=2)
        try:
            self.db = sqlite3.connect("", check_same_thread=False)
        except BaseException:
            _OPEN_INDEXES.release()
            raise
        self.close = weakref.finalize(self, _close, self.db)
        self.lock = threading.Lock()
        try:
            self._initialize()
        except BaseException:
            self.close()
            raise

    def _initialize(self):
        self.db.executescript(f"""
            PRAGMA page_size=4096;
            PRAGMA max_page_count={_MAX_PAGES};
            PRAGMA cache_size=-2048;
            PRAGMA journal_mode=OFF;
            PRAGMA temp_store=FILE;
            CREATE TABLE spans (key TEXT UNIQUE, payload BLOB);
        """)


class SpanIndex:
    """Decode one span at a time. Never release the input budget for a single oversized record."""

    def __init__(self, check, attributes):
        self.check = check
        self.attributes = attributes
        self.records = {}
        self.size = self.decoded_size = 0
        self.storage = None
        self.projected = self.needs_agent_names = False

    def __contains__(self, key):
        if self.storage is None:
            return key in self.records
        return self.storage.db.execute("SELECT 1 FROM spans WHERE key=?", (key,)).fetchone() is not None

    def spill(self):
        if self.storage is None:
            self.storage = TemporaryIndex()
            self.storage.db.executemany("INSERT INTO spans(key,payload) VALUES (?,?)", self.records.items())
            self.records.clear()
            self.check(retained=-self.size + 2 * 1024 * 1024)
            self.size = 0

    def __setitem__(self, key, pair):
        span, _ = pair
        self.needs_agent_names |= span.get("name") == "memory.prepare"
        raw = _encode(span)
        self.decoded_size += len(raw)
        packed = zlib.compress(raw, level=1)
        size = len(packed) + len(key.encode()) * 4 + 256
        self.check(retained=size)
        if self.storage is None and (
            len(self.records) >= MEMORY_SPANS
            or self.size + size > _MEMORY_BYTES
            or self.decoded_size > _MEMORY_BYTES
        ):
            self.spill()
        if self.storage is None:
            self.size += size
            self.records[key] = packed
        else:
            self.storage.db.execute("INSERT INTO spans(key,payload) VALUES (?,?)", (key, packed))
            self.check(retained=-size)

    def _read(self, packed):
        self.check()
        span = decode(packed)
        return span, self.attributes(span.get("attributes", []))

    def __getitem__(self, key):
        if self.storage is None:
            return self._read(self.records[key])
        return self._read(self.storage.db.execute("SELECT payload FROM spans WHERE key=?", (key,)).fetchone()[0])

    def project(self):
        """Release consumed pages before the projected graph grows to its full size."""
        db = self.storage.db
        last = 0
        while True:
            rows = db.execute("SELECT rowid,key,payload FROM spans WHERE rowid>? ORDER BY rowid LIMIT 256", (last,))
            previous = last
            for last, key, packed in rows:
                yield key, self._read(packed)
            if last == previous:
                break
            db.execute("DELETE FROM spans WHERE rowid<=?", (last,))
        db.execute("DROP TABLE spans")
        self.projected = True

    def items(self):
        if self.projected:
            for key, packed in self.storage.db.execute("SELECT key,payload FROM links ORDER BY rowid"):
                self.check()
                yield key, decode(packed)
            return
        entries = self.records.items() if self.storage is None else self.storage.db.execute(
            "SELECT key,payload FROM spans ORDER BY rowid"
        )
        for key, packed in entries:
            yield key, self._read(packed)

    def values(self):
        for _, pair in self.items():
            yield pair
