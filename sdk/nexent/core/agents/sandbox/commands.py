# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Prepare a checked image invocation without accepting arbitrary argv."""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Callable, Iterator

from nexent.core.agents.resources.workspace import SandboxWorkspace
from nexent.core.agents.sandbox.command_spec import VERSION, SandboxCommand
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel, SandboxScope, ShellPolicy


if TYPE_CHECKING:
    from nexent.core.agents.sandbox.execution import SandboxEnvironmentLease, SandboxPoolManager
    from nexent.core.agents.sandbox.run_session import RunSandboxSession
    from nexent.core.concurrency import RunCancellationScope


LAUNCHER = ("/usr/local/bin/python3", "-I", "-S", "-B", "/usr/local/libexec/nexent/launcher.py")
# A 64 KiB result may be JSON escaped to six bytes per input byte.
RESPONSE_LIMIT = 512 * 1024


@dataclass(frozen=True)
class CommandContext:
    """Trusted SDK binding. Authorization must explicitly allow the requested operation."""

    config: SandboxConfig
    authorize: Callable[[object, SandboxCommand], bool]
    cancellation_scope: RunCancellationScope | None = None
    session: RunSandboxSession | None = None


@dataclass(frozen=True)
class PreparedCommand:
    command: SandboxCommand
    workspace: SandboxWorkspace
    lease: SandboxEnvironmentLease = field(repr=False)

    def launcher_argv(self) -> tuple[str, ...]:
        """Only validated metadata goes into argv. The body travels over stdin."""
        root = self.workspace.container_root
        if not root.is_relative_to("/mnt/nexent/workdir"):
            raise PermissionError("Unsupported workspace mount")
        self.lease.connection
        payload = {
            "version": VERSION, "run_id": root.name, "root": str(root), "command": self.command.command,
            "args": self.command.argv[1:] if not self.command.mutating else [
                *self.command.options, "--", *self.command.paths,
            ],
        }
        if self.command.mutating:
            payload.update(mode=self.command.mode, size=len((self.command.content or "").encode()))
        return (*LAUNCHER, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


@contextmanager
def borrow_command(context: CommandContext, request: SandboxCommand, *,
                   pool: SandboxPoolManager) -> Iterator[PreparedCommand]:
    config = context.config
    state, verifier = config.task_state, config.task_verifier
    enabled = (ShellPolicy.RESTRICTED, ShellPolicy.BOXED)
    if (state is None or not callable(verifier) or not callable(context.authorize)
            or config.shell_policy not in enabled
            or not isinstance(config.level, SandboxLevel)
            or config.level not in (SandboxLevel.DOCKER, SandboxLevel.KUBERNETES)
            or not isinstance(config.scope, SandboxScope)
            or (config.scope == SandboxScope.SESSION) != (context.session is not None)
            or (context.session is not None and config.level != SandboxLevel.DOCKER)):
        raise PermissionError("Missing verified task binding")

    # Never retain the write body in a lease validation callback.
    operation = replace(request, content=None)

    def verify(owner):
        if (config.task_state is not state or config.task_verifier is not verifier or config.shell_policy not in enabled
                or context.authorize(owner, operation) is not True):
            raise PermissionError("Command authority revoked")

    with state.reserve(write=request.mutating), pool.acquire_environment(
        config, logging.getLogger(__name__), session=context.session.session if context.session else None,
        cancellation_scope=context.cancellation_scope, check_policy=verify,
    ) as lease:
        if not isinstance(lease.task_workspace, SandboxWorkspace):
            raise PermissionError("Unverified command workspace")
        if context.session is not None:
            context.session.retain_group(lease.session_container_group)
        yield PreparedCommand(request, lease.task_workspace, lease)
