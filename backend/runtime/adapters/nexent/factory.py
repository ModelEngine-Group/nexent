# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Construct SDK run objects from prepared values and local execution settings."""

import threading
from pathlib import Path

from contracts.constants import environment
from infrastructure.sandbox_deployment import get_sandbox_minio_client
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.utils.observer import MessageObserver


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


def materialize_run(*, agent_config, workspace_path, workspace_root, sandbox_config, **values) -> AgentRunInfo:
    """Attach the sandbox workspace and output storage to the SDK run."""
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

    return build_run_info(
        agent_config=agent_config,
        workspace_path=workspace_path,
        sandbox_config=sandbox_config,
        minio_client=sandbox_minio_client,
        **values,
    )
