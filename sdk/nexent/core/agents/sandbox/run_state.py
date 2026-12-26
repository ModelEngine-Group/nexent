# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Shared run ownership and workspace coordination, independent of tool authorization."""

from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock


# Only the bridge's saved host context receives the matching capability.
callback_owner = ContextVar("sandbox_callback_owner", default=None)
python_owner = ContextVar("sandbox_python_owner", default=None)


class SandboxRunState:
    """One root owns cleanup. Children share reservations and unresolved references."""

    def __init__(self, root, *, parallel_python=False):
        self.root = root
        self._lock = Lock()
        self._closed = False
        self._frozen = False
        self._owns_hold = False
        self._readers = 0
        self._writer = None
        self._parallel_python = parallel_python
        self._kernels = {}
        self._generation = None
        self._pending = {}
        self.last_append = None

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

    def reconcile_pending(self, execution_id, verify=None, *, discard=False):
        """Runtime-only proof of original process exit AND observed final file state.

        The verifier must independently match the original target and execution.
        Only a tracked Kubernetes write on a closed, unpublished run may be discarded.
        Never accept a replacement target, elapsed time or an absent socket as proof.
        """
        with self._lock:
            pending = self._pending.get(execution_id)
            if (pending is None or pending.reconciling or not self._frozen
                    or self._writer or self._readers or self._kernels
                    or (discard and (not self._closed or pending.session_probe is None))
                    or (not discard and not callable(verify))):
                return False
            pending.reconciling = True
        try:
            if pending.session_probe is not None and not pending.session_probe():
                return False
            # After close, publication is disabled and Runtime removes the entire
            # retained workspace. Never infer a successful write from process exit.
            outcome = "discarded" if discard else verify(pending)
            if not discard and outcome not in ("unchanged", "committed", "partial"):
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
    def reserve_python(self, kernel_id):
        """Share a pinned run only across distinct kernels, never with a workspace operation."""
        if not self._parallel_python or not kernel_id or not self._generation:
            with self.reserve(write=True, owner=python_owner.get()):
                yield
            return
        with self._lock:
            if self._closed or self._frozen or self._writer or self._readers or kernel_id in self._kernels:
                raise RuntimeError("Sandbox workspace busy or retained")
            self._kernels[kernel_id] = python_owner.get() or object()
        try:
            yield
        finally:
            with self._lock:
                if self._writer:
                    # A synchronous callback outlived this kernel invocation.
                    self._frozen = self.root._retain_workspace = True
                self._kernels.pop(kernel_id)

    @contextmanager
    def reserve(self, *, write=False, owner=None):
        with self._lock:
            parent = self._writer
            callback = callback_owner.get()
            borrowing = len(self._kernels) == 1 and next(iter(self._kernels.values())) is callback
            if (self._closed or self._frozen or (parent and parent is not callback)
                    or (self._kernels and not borrowing) or (write and self._readers)):
                raise RuntimeError("Sandbox workspace busy or retained")
            # A synchronous callback borrows the writer, even for a read.
            if write or parent or borrowing:
                self._writer = current = owner or object()
            else:
                self._readers += 1
        try:
            yield
        finally:
            with self._lock:
                if write or parent or borrowing:
                    if self._writer is current:
                        self._writer = parent
                    else:
                        # A callback outlived its submitting execution.
                        self._frozen = self.root._retain_workspace = True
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
            if self._readers or self._writer or self._kernels or self._pending:
                self.root._retain_workspace = True
