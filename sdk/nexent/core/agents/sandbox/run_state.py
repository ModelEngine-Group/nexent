# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Shared run ownership and workspace coordination, independent of tool authorization."""

from contextlib import contextmanager
from threading import Lock


class SandboxRunState:
    """One root owns cleanup. Children share reservations and unresolved references."""

    def __init__(self, root):
        self.root = root
        self._lock = Lock()
        self._closed = False
        self._frozen = False
        self._owns_hold = False
        self._readers = 0
        self._writer = False
        self._generation = None
        self._pending = {}

    def pin_generation(self, generation):
        with self._lock:
            if self._closed or self._frozen or not generation or self._generation not in (None, generation):
                raise RuntimeError("Sandbox run target changed or unavailable")
            self._generation = generation

    @property
    def pending(self):
        with self._lock:
            return next(iter(self._pending.values()), None)

    def freeze(self):
        with self._lock:
            if not self._frozen:
                self._owns_hold = not self.root._retain_workspace
            self._frozen = True
            self.root._retain_workspace = True

    def reconcile_pending(self, execution_id, verify):
        """Runtime-only proof of original process exit AND observed final file state.

        The verifier must independently match the original target and execution.
        Never accept a replacement target, elapsed time or an absent socket as proof.
        """
        with self._lock:
            pending = self._pending.get(execution_id)
            if pending is None or pending.reconciling or not self._frozen or self._writer or self._readers:
                return False
            pending.reconciling = True
        try:
            outcome = verify(pending)
            if outcome not in ("unchanged", "committed", "partial"):
                return False
            # External cleanup may block or fail. Stay fenced until every
            # original reference is released, without holding the run mutex.
            pending.release_reconciled()
            with self._lock:
                self._pending.pop(execution_id)
                if not self._pending:
                    self._frozen = False
                    if self._owns_hold and not self._closed:
                        self.root._retain_workspace = False
        finally:
            with self._lock:
                pending.reconciling = False
        return pending, outcome

    @contextmanager
    def reserve(self, *, write=False):
        with self._lock:
            if self._closed or self._frozen or self._writer or (write and self._readers):
                raise RuntimeError("Sandbox workspace busy or retained")
            if write:
                self._writer = True
            else:
                self._readers += 1
        try:
            yield
        finally:
            with self._lock:
                if write:
                    self._writer = False
                else:
                    self._readers -= 1

    @contextmanager
    def exclusive(self):
        """Keep an interrupted opaque operation fenced until its outcome is known."""
        with self.reserve(write=True):
            try:
                yield
            except BaseException:
                self.freeze()
                raise

    def close(self):
        with self._lock:
            self._closed = True
            if self._readers or self._writer or self._pending:
                self.root._retain_workspace = True
