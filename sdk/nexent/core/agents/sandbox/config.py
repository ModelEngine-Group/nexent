# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Shared sandbox configuration; no executor construction or environment reads."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from nexent.core.agents.resources.workspace import DockerWorkspaceMount, SandboxWorkspace, validate_container_root
from nexent.core.agents.sandbox.run_state import SandboxRunState
from nexent.core.agents.sandbox_contracts import (
    SandboxBackendUnavailableError,
    SandboxOwner,
    SandboxProxyBinding,
    SystemSandboxProfile,
)


class SandboxLevel(str, Enum):
    """Sandbox execution backend; the values are not security rankings."""

    LOCAL = "local"
    DOCKER = "docker"
    KUBERNETES = "kubernetes"
    WASM = "wasm"


class SandboxScope(str, Enum):
    """
    Container lifecycle scope — controls when a sandbox container is created
    and destroyed.

    - SESSION (default): one container per agent_run, destroyed when the run ends.
      Provides strict multi-tenant isolation between concurrent runs.

    - SYSTEM: a persistent Docker container shared by all agent runs system-wide.
      Each run receives a dedicated Jupyter kernel in that container, so kernel
      state is isolated between concurrent runs while container cold-start is
      avoided. The container remains until application shutdown or failure.
    """

    SESSION = "session"
    SYSTEM = "system"


class SandboxNetworkMode(str, Enum):
    """Network authorization modes in the serialized sandbox policy."""

    DISABLED = "disabled"
    RESTRICTED = "restricted"
    ENABLED = "enabled"


def resolve_network_mode(
    policy: Mapping[str, Any], *, default: SandboxNetworkMode = SandboxNetworkMode.DISABLED,
) -> SandboxNetworkMode:
    """Resolve serialized modes without treating missing and invalid inputs alike."""
    legacy_mode = None
    if "network_disabled" in policy:
        value = policy["network_disabled"]
        if type(value) is not bool:
            raise ValueError("Sandbox network_disabled must be a boolean")
        legacy_mode = SandboxNetworkMode.DISABLED if value else SandboxNetworkMode.ENABLED
    if "network_mode" not in policy:
        return legacy_mode or default

    value = policy["network_mode"]
    if not isinstance(value, str):
        raise ValueError("Sandbox network_mode must be disabled, restricted or enabled")
    try:
        mode = SandboxNetworkMode(value.strip().lower())
    except ValueError as exc:
        raise ValueError("Sandbox network_mode must be disabled, restricted or enabled") from exc
    if legacy_mode is not None and legacy_mode != mode:
        raise ValueError("Sandbox network_mode and network_disabled conflict")
    return mode


class ShellPolicy(str, Enum):
    """
    Shell command execution policy inside the sandbox container.

    - DISABLED (recommended default): blocks ``subprocess`` and ``os`` shell
      invocations at AST-parse time before they reach the container.

    - RESTRICTED: V2 — allows only an explicit command allowlist.

    - BOXED: no interception; container filesystem isolation is the only
      guard.  NOT recommended for multi-tenant deployments.
    """

    DISABLED = "disabled"
    RESTRICTED = "restricted"
    BOXED = "boxed"


@dataclass
class SandboxConfig:
    """
    Sandbox execution configuration, injected by the backend service layer.

    Every field is optional; defaults match the existing process-local behaviour
    so that an all-None / all-default config is equivalent to leaving sandboxing
    disabled.
    """

    level: SandboxLevel = SandboxLevel.LOCAL
    scope: SandboxScope = SandboxScope.SESSION
    docker_image: str = "nexent/nexent-sandbox:latest"
    memory_limit_mb: int = 2048
    cpu_quota: float = 1.0
    network_disabled: bool = True
    timeout_seconds: int = 120
    host_tool_timeout_seconds: Optional[float] = None
    shell_policy: ShellPolicy = ShellPolicy.DISABLED
    output_dir: str = "/home/sandbox/workdir/output"
    auto_sync_outputs: bool = True
    extra_kwargs: dict[str, Any] = field(default_factory=dict)
    workspace_mode: str = "legacy"
    container_workspace_root: str = ""
    failure_policy: str = "local"
    owner: Optional[SandboxOwner] = None
    system_profile: Optional[SystemSandboxProfile] = None
    runtime_backend: Any = field(default=None, repr=False)
    callback_registry: Any = field(default=None, repr=False)
    callback_endpoint: Optional[str] = None
    workspace_access: Any = field(default=None, repr=False)
    run_lifecycle: Any = field(default=None, repr=False)
    # The deployment supplies this path separately from serialized Agent policies.
    docker_workspace_source: Optional[str] = None
    # Runtime-only capability. Never hydrate this from serialized policies.
    task_verifier: Callable[[Any], SandboxWorkspace] | None = field(default=None, repr=False, compare=False)
    task_state: SandboxRunState | None = field(default=None, repr=False, compare=False)
    docker_references: Any = field(default=None, repr=False, compare=False)
    # Set only by a trusted deployment adapter, never by serialized Agent policy.
    require_internal_docker_network: bool = False
    isolate_docker_session_network: bool = False
    network_proxy: SandboxProxyBinding | None = field(default=None, repr=False)

    @property
    def execution_image(self) -> str:
        """Retain docker_image as the compatible serialized image field."""
        return self.docker_image

    def __post_init__(self) -> None:
        if type(self.network_disabled) is not bool:
            raise ValueError("Sandbox network_disabled must be a boolean")
        if self.level == SandboxLevel.KUBERNETES and self.scope != SandboxScope.SYSTEM:
            raise ValueError("Kubernetes SESSION sandbox is not supported in S1")
        if self.workspace_mode not in {"legacy", "bind"}:
            raise ValueError("Unknown sandbox workspace mode")
        if self.failure_policy not in {"local", "error"}:
            raise ValueError("Unknown sandbox failure policy")
        if self.network_proxy is not None and (not self.network_disabled or self.failure_policy != "error"
                or self.level not in (SandboxLevel.DOCKER, SandboxLevel.KUBERNETES)):
            raise ValueError("Restricted networking requires an isolated backend with no local fallback")
        if self.workspace_mode == "bind":
            validate_container_root(self.container_workspace_root)

    def bind_workspace(self) -> Optional[SandboxWorkspace]:
        """Build the explicit mount mapping; never infer a mode from the host OS."""
        if self.workspace_mode != "bind":
            return None
        root = self.extra_kwargs.get("workspace_root")
        if not root or not Path(root).is_absolute():
            raise ValueError("bind workspace requires an absolute host workspace_root")
        return SandboxWorkspace(Path(root), validate_container_root(self.container_workspace_root))

    def docker_workspace(self) -> Optional[DockerWorkspaceMount]:
        """Resolve the Docker mount without changing the Runtime's workspace paths."""
        mapping = self.bind_workspace()
        if mapping is not None:
            source = self.docker_workspace_source or str(mapping.host_root)
            return DockerWorkspaceMount(source, mapping.container_root)
        if self.docker_workspace_source:
            root = self.extra_kwargs.get("workspace_root")
            if not root or not Path(root).is_absolute():
                raise ValueError("Docker workspace requires an absolute workspace_root")
            target = validate_container_root(str(Path(root).resolve()))
            return DockerWorkspaceMount(self.docker_workspace_source, target)
        return None

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]], *, network_proxy: SandboxProxyBinding | None = None) -> "SandboxConfig":
        """Build a SandboxConfig from a plain dict (e.g. from AgentConfig.sandbox_policy)."""
        if not data:
            return cls()
        network_mode = resolve_network_mode(data)
        if network_mode == SandboxNetworkMode.RESTRICTED and network_proxy is None:
            raise SandboxBackendUnavailableError("Restricted sandbox networking requires a verified proxy and isolation")
        host_tool_timeout_raw = data.get("host_tool_timeout_seconds")
        host_tool_timeout_seconds = None
        if host_tool_timeout_raw not in (None, ""):
            parsed_timeout = float(host_tool_timeout_raw)
            if parsed_timeout > 0:
                host_tool_timeout_seconds = parsed_timeout
        return cls(
            level=SandboxLevel(data.get("level", "local")),
            scope=SandboxScope(data.get("scope", "session")),
            docker_image=data.get("docker_image", "nexent/nexent-sandbox:latest"),
            memory_limit_mb=int(data.get("memory_limit_mb", 2048)),
            cpu_quota=float(data.get("cpu_quota", 1.0)),
            network_disabled=network_mode != SandboxNetworkMode.ENABLED,
            network_proxy=network_proxy if network_mode == SandboxNetworkMode.RESTRICTED else None,
            timeout_seconds=int(data.get("timeout_seconds", 120)),
            host_tool_timeout_seconds=host_tool_timeout_seconds,
            shell_policy=ShellPolicy(data.get("shell_policy", "disabled")),
            output_dir=data.get("output_dir", "/home/sandbox/workdir/output"),
            auto_sync_outputs=bool(data.get("auto_sync_outputs", True)),
            extra_kwargs=data.get("extra_kwargs", {}),
            workspace_mode=data.get("workspace_mode", "legacy"),
            container_workspace_root=data.get("container_workspace_root", ""),
            failure_policy=data.get("failure_policy", "local"),
        )
