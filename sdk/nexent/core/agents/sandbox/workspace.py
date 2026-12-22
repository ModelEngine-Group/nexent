# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Trusted ownership and immutable workspace mapping for shared tasks."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from nexent.core.agents.resources.workspace import SandboxWorkspace
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel, SandboxScope
from nexent.core.agents.sandbox_contracts import SandboxOwner, SystemSandboxProfile


@dataclass(frozen=True)
class RunWorkspace:
    tenant_id: str
    user_id: str
    run_id: str
    mapping: SandboxWorkspace
    level: SandboxLevel
    scope: SandboxScope
    owner: SandboxOwner | None
    profile: SystemSandboxProfile | None
    docker_workspace_source: str | None

    @property
    def root(self) -> PurePosixPath:
        return self.mapping.container_root

    def validate_mapping(self, config: SandboxConfig) -> None:
        mapping = config.bind_workspace()
        if (config.level != self.level or config.scope != self.scope or mapping is None
                or config.docker_workspace_source != self.docker_workspace_source
                or Path(config.extra_kwargs.get("workspace_path") or "") != self.mapping.host_root
                or mapping.for_run(self.mapping.host_root) != self.mapping):
            raise PermissionError("Sandbox workspace changed")
        if self.level is SandboxLevel.KUBERNETES:
            if not self.owner or not self.profile or config.owner != self.owner or config.system_profile != self.profile:
                raise PermissionError("Kubernetes sandbox configuration changed")
            self.profile.validate_config(config)
