# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Single-instance, short-lived storage for import previews and results."""

import base64
import json
import time
from dataclasses import dataclass
from threading import Lock, Timer
from uuid import uuid4


class ImportBatchError(ValueError):
    """A prepared batch cannot be used by this request."""


@dataclass
class ImportEntry:
    owner: tuple[str, str]
    kind: str
    data: bytes
    expires_at: float
    timer: Timer


class ImportCache:
    def __init__(self, *, ttl=600, capacity=64):
        self.ttl = ttl
        self.capacity = capacity
        self.entries: dict[str, ImportEntry] = {}
        self.lock = Lock()

    def _drop(self, batch_id):
        entry = self.entries.pop(batch_id, None)
        if entry:
            entry.timer.cancel()

    def _expire(self, batch_id, deadline):
        with self.lock:
            entry = self.entries.get(batch_id)
            if entry and entry.expires_at == deadline:
                self._drop(batch_id)

    def _save(self, batch_id, owner, kind, value):
        data = base64.b64encode(json.dumps(value, ensure_ascii=False).encode())
        deadline = time.monotonic() + self.ttl
        timer = Timer(self.ttl, self._expire, (batch_id, deadline))
        timer.daemon = True
        self.entries[batch_id] = ImportEntry(owner, kind, data, deadline, timer)
        timer.start()

    def _lookup(self, batch_id, owner, kind=None):
        entry = self.entries.get(batch_id)
        if entry and entry.expires_at <= time.monotonic():
            self._drop(batch_id)
            entry = None
        if not entry or entry.owner != owner or (kind and entry.kind != kind):
            raise ImportBatchError("batch_unavailable")
        return entry

    def prepare(self, owner, value):
        with self.lock:
            if len(self.entries) >= self.capacity:
                raise ImportBatchError("batch_capacity")
            batch_id = uuid4().hex
            self._save(batch_id, owner, "preview", value)
            return batch_id

    def preview(self, batch_id, owner, *, renew=False):
        with self.lock:
            entry = self._lookup(batch_id, owner, "preview")
            value = json.loads(base64.b64decode(entry.data))
            if renew:
                self._drop(batch_id)
                self._save(batch_id, owner, "preview", value)
            return value

    def finish(self, batch_id, owner, value):
        with self.lock:
            try:
                self._lookup(batch_id, owner, "preview")
            except ImportBatchError:
                return False
            self._drop(batch_id)
            self._save(batch_id, owner, "result", value)
            return True

    def consume_result(self, batch_id, owner, make_file):
        with self.lock:
            entry = self._lookup(batch_id, owner, "result")
            workbook = make_file(json.loads(base64.b64decode(entry.data)))
            self._drop(batch_id)
            return workbook

    def discard(self, batch_id, owner):
        with self.lock:
            entry = self.entries.get(batch_id)
            if entry and entry.owner == owner:
                self._drop(batch_id)
