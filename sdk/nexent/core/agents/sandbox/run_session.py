# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Keep the first Docker SESSION environment owned by the top-level run."""

from concurrent.futures import CancelledError
from threading import Lock

from nexent.core.agents.sandbox.execution import SandboxPoolManager, SandboxSession, _SessionDockerContainerGroup


class RunSandboxSession:
    """Share one lazy owner while each invocation holds its own kernel or process lease."""

    def __init__(self):
        self.session = SandboxSession()
        self._lock = Lock()
        self._release = None
        self._retained_group = None
        self._closed = False

    def hold(self, config, logger, *, cancellation_scope, host_tools_exist):
        while not self._lock.acquire(timeout=0.1):
            if cancellation_scope is not None and cancellation_scope.cancelled:
                raise CancelledError("Sandbox SESSION acquisition cancelled")
        try:
            if self._closed:
                raise CancelledError("Sandbox run has closed")
            if self._release is None:
                lease = SandboxPoolManager.get_instance().acquire_environment(
                    config, logger, session=self.session, cancellation_scope=cancellation_scope,
                    host_tools_exist=host_tools_exist,
                )
                self._release = lease.close
                self._retained_group = self.session._group
            return self.session
        finally:
            self._lock.release()

    def retain_owner_of(self, executor):
        group = getattr(executor, "_nexent_session_container_group", None)
        if not isinstance(group, _SessionDockerContainerGroup):
            return
        self.retain_group(group)

    def retain_group(self, group: _SessionDockerContainerGroup):
        """Keep the same verified owner alive regardless of which tool ran first."""
        with self._lock:
            if self._closed:
                raise CancelledError("Sandbox run has closed")
            if self._retained_group is not None and self._retained_group is not group:
                raise ValueError("Agent tree cannot use multiple session sandbox containers")
            if self._release is None:
                group.acquire()
                self._retained_group = group
                self._release = group.release

    def close(self):
        with self._lock:
            self._closed = True
            self._retained_group = None
            release, self._release = self._release, None
        if release is not None:
            release()
