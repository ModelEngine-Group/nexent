# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Construct SDK run objects from prepared values and local execution settings."""

import os
import re
import threading
from dataclasses import replace
from pathlib import Path

from contracts.constants import environment
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.sandbox.config import (
    SandboxConfig,
    SandboxLevel,
    SandboxScope,
)
from nexent.core.agents.sandbox.run_state import SandboxRunState
from nexent.core.agents.sandbox.workspace import RunWorkspace
from nexent.core.utils.observer import MessageObserver

from runtime.execution.workspace_paths import create_run_workspace
from runtime.sandbox.deployment import get_sandbox_minio_client


def build_run_info(*, language="zh", **prepared_values) -> AgentRunInfo:
    """Own local observer/cancellation primitives while preserving injected identities."""
    if "observer" not in prepared_values:
        prepared_values["observer"] = MessageObserver(lang=language)
    if "stop_event" not in prepared_values:
        prepared_values["stop_event"] = threading.Event()
    prepared_values.setdefault("collaboration_timeout_seconds", environment.RUNTIME_AGENT_COLLABORATION_TIMEOUT_SECONDS)
    prepared_values.setdefault("tool_call_timeout_seconds", environment.DEFAULT_TOOL_CALL_TIMEOUT)
    prepared_values["require_remote_isolation"] = environment.NEXENT_SANDBOX_REQUIRE_REMOTE_ISOLATION
    return AgentRunInfo(**prepared_values)


def materialize_run(*, agent_config, workspace_path, workspace_root, sandbox_config, command_access=None, **values) -> AgentRunInfo:
    """Attach the sandbox workspace and output storage to the SDK run."""
    if isinstance(sandbox_config, SandboxConfig) and (
        sandbox_config.task_verifier is not None or sandbox_config.task_state is not None
        or sandbox_config.docker_references is not None
    ):
        raise PermissionError("A verified sandbox configuration cannot be reused for another run")
    sandbox_minio_client = (
        get_sandbox_minio_client() if sandbox_config and sandbox_config.auto_sync_outputs else None
    )
    if sandbox_config is not None:
        sandbox_config.output_dir = str(Path(workspace_path) / "outputs")
        sandbox_config.extra_kwargs = {
            **sandbox_config.extra_kwargs,
            "workspace_root": str(Path(workspace_root).resolve()),
            "workspace_path": workspace_path,
        }
        if getattr(sandbox_config.level, "value", sandbox_config.level) == "docker":
            legacy_system = (
                sandbox_config.workspace_mode == "legacy"
                and getattr(sandbox_config.scope, "value", sandbox_config.scope) == "system"
            )
            docker_workspace_source = environment.NEXENT_SANDBOX_DOCKER_WORKSPACE_SOURCE
            if docker_workspace_source and (legacy_system or sandbox_config.workspace_mode == "bind"):
                sandbox_config.docker_workspace_source = docker_workspace_source
                sandbox_config.extra_kwargs["shared_workspace"] = True
            elif legacy_system:
                sandbox_config.extra_kwargs.update(
                    {"workspace_volume_name": environment.NEXENT_SANDBOX_WORKSPACE_VOLUME, "shared_workspace": True}
                )

    info = build_run_info(
        agent_config=agent_config,
        workspace_path=workspace_path,
        sandbox_config=sandbox_config,
        minio_client=sandbox_minio_client,
        **values,
    )
    if not isinstance(sandbox_config, SandboxConfig):
        return info
    if ((sandbox_config.scope != SandboxScope.SYSTEM and command_access is None)
            or sandbox_config.level not in (SandboxLevel.DOCKER, SandboxLevel.KUBERNETES)
            or sandbox_config.workspace_mode != "bind"
            or sandbox_config.container_workspace_root != "/mnt/nexent/workdir"):
        return info
    workspace = _task_workspace(info)
    if workspace is None:
        raise PermissionError("Missing verified shared task workspace")
    if (sandbox_config.level == SandboxLevel.DOCKER and sandbox_config.scope == SandboxScope.SYSTEM
            and os.name == "posix"
            and Path(workspace_root).resolve() == Path(environment.AGENT_WORKSPACE_ROOT)):
        from runtime.sandbox.journal import DockerTaskReferences, SandboxRunJournal

        control = Path(environment.NEXENT_SANDBOX_WORKSPACE_MOUNT) / ".sandbox-control"
        if not control.is_absolute() or control.resolve().is_relative_to(Path(workspace_root).resolve()):
            raise PermissionError("Docker control records must be outside the sandbox mount")
        refs = DockerTaskReferences(SandboxRunJournal(control), sandbox_config.docker_workspace().mount_id,
                                    workspace.tenant_id, workspace.user_id, workspace.run_id)
        sandbox_config = info.sandbox_config = replace(sandbox_config, docker_references=refs)

    state = SandboxRunState(info, parallel_python=command_access is None)
    sandbox_config = info.sandbox_config = replace(sandbox_config, task_state=state)
    if sandbox_config.level == SandboxLevel.DOCKER:
        from runtime.sandbox.workspace import prepare_docker_task

        prepare_docker_task(workspace.mapping.host_root, environment.NEXENT_SANDBOX_EXECUTION_GID)

    def verify_task(owner):
        if sandbox_config.level == SandboxLevel.KUBERNETES and (
            owner.owner != workspace.owner or owner.profile != workspace.profile
        ):
            raise PermissionError("Shared sandbox owner changed")
        if (info.run_role != "root" or info.sandbox_config is not sandbox_config
                or sandbox_config.task_state is not state or sandbox_config.task_verifier is not verify_task
                or (info.tenant_id, info.user_id, info.workspace_run_id) != (
                    workspace.tenant_id, workspace.user_id, workspace.run_id)
                or not info.workspace_path or Path(info.workspace_path) != workspace.mapping.host_root):
            raise PermissionError("Shared task ownership changed")
        if command_access is not None and (
            info._sandbox_commands is not command_access or not command_access.active(info)
        ):
            raise PermissionError("Published command access changed")
        workspace.validate_mapping(sandbox_config)
        return workspace.mapping

    info._sandbox_commands = command_access
    sandbox_config.task_verifier = verify_task
    return info


def _task_workspace(info: AgentRunInfo) -> RunWorkspace | None:
    """Only Runtime can associate the prepared actor with the top-level run."""
    config = info.sandbox_config
    tenant, user, run = info.tenant_id, info.user_id, info.workspace_run_id
    if not all(value and value.strip() for value in (tenant, user, run, info.workspace_path)):
        return None
    if not re.fullmatch(r"[0-9a-f]{32}", run):
        return None
    try:
        mapping = config.bind_workspace()
        if mapping is None:
            return None
        if config.level is SandboxLevel.KUBERNETES:
            access = config.workspace_access
            if access is None or access.owner != config.owner or mapping.host_root != access.owner_root:
                return None
            expected = access.run_path(tenant, user, run)
        elif config.level is SandboxLevel.DOCKER:
            expected = Path(create_run_workspace(user, run, workspace_root=mapping.host_root))
        else:
            return None
        if expected != Path(info.workspace_path) or expected.resolve() != expected:
            return None
        return RunWorkspace(
            tenant_id=tenant, user_id=user, run_id=run, mapping=mapping.for_run(expected),
            level=config.level, scope=config.scope, owner=config.owner, profile=config.system_profile,
            docker_workspace_source=config.docker_workspace_source,
        )
    except (ValueError, OSError, RuntimeError):
        return None
