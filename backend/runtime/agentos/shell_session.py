# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Match published grants against the existing sandbox deployment."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from contracts.constants import environment
from nexent.core.agents.contracts.config import ToolConfig
from nexent.core.agents.sandbox.config import SandboxLevel, SandboxScope, ShellPolicy
from nexent.core.agents.sandbox.tool_policy import CommandAccess, ShellAccess, command_network_is_offline
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from nexent.core.agents.orchestration.builtin_tools import (
    AUTOMATION_PROPOSAL_TOOL,
    PLAN_TOOL_NAMES,
    SANDBOX_COMMAND_TOOL,
    build_plan_tool_configs,
    build_sandbox_command_tool_config,
)
from tools.local.system_descriptions import read_system_tool_descriptions, system_tool_description


class ShellGrant(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    tenant_id: str = Field(min_length=1)
    agent_id: int = Field(gt=0)
    version_no: int = Field(gt=0)
    access: Literal["read", "write", "python"]


@lru_cache(maxsize=1)
def _grants(raw):
    result = {}
    for grant in TypeAdapter(list[ShellGrant]).validate_json(raw):
        key = grant.tenant_id, grant.agent_id, grant.version_no
        if key in result:
            raise ValueError("Duplicate Shell grant")
        result[key] = grant
    return result


def grant_for(payload, actor):
    raw = environment.NEXENT_SANDBOX_SHELL_GRANTS
    if not raw or payload.automation_proposal_only or payload.workbench_config_version is not None:
        return None
    resource = payload.resource
    return _grants(raw).get((actor.tenant_id, resource.agent_id, resource.version_no))


def bind_turn(agent, config, actor, run_id, workspace_path, grant, core, storage):
    """Narrow a dedicated published agent to Shell and optional sandboxed Python."""
    uid = environment.NEXENT_SANDBOX_EXECUTION_UID
    gid = environment.NEXENT_SANDBOX_EXECUTION_GID
    if (grant.tenant_id, grant.agent_id, grant.version_no) != (actor.tenant_id, agent.agent_id, agent.version_no):
        raise ValueError("Published Shell identity changed")
    if (environment.NEXENT_SANDBOX_SHELL_POLICY != "restricted"
            or config is None or config.level not in {SandboxLevel.DOCKER, SandboxLevel.KUBERNETES}
            or config.workspace_mode != "bind" or config.failure_policy != "error"
            or not command_network_is_offline(config) or config.shell_policy != ShellPolicy.RESTRICTED
            or config.container_workspace_root != "/mnt/nexent/workdir"
            or config.docker_image != environment.NEXENT_SANDBOX_DOCKER_IMAGE or uid <= 0 or gid <= 0
            or core not in {"jiuwen", "smolagents"}):
        raise ValueError("Shell requires an isolated restricted deployment")
    if agent.worker_agents or agent.external_a2a_agents:
        raise ValueError("Shell requires a dedicated agent without delegation")
    # Native snapshots can include implicit file, scheduling and parallel tools.
    # A dedicated grant narrows that set. Never delegate a scoped workspace to another executor.
    supported = {"upload_to_s3", "download_from_s3", "parallel_executor",
                 AUTOMATION_PROPOSAL_TOOL, SANDBOX_COMMAND_TOOL}
    if agent.enable_planning:
        # Chat requests planning by default. Only discard the canonical host-provided pair.
        plans = [tool for tool in agent.tools or [] if tool.name in PLAN_TOOL_NAMES]
        if len(plans) != len(PLAN_TOOL_NAMES) or any(tool not in plans for tool in build_plan_tool_configs()):
            raise ValueError("Unexpected planning tools for a dedicated Shell agent")
        supported.update(PLAN_TOOL_NAMES)
    if any(t.name not in supported for t in agent.tools or []):
        classes = sorted({t.class_name for t in agent.tools if t.name not in supported})
        raise ValueError(f"Dedicated Shell agent has incompatible tools: {classes!r}")
    registrations = [t for t in agent.tools if t.name == SANDBOX_COMMAND_TOOL]
    if registrations and registrations != [build_sandbox_command_tool_config()]:
        raise ValueError("Noncanonical sandbox tool")
    if config.level == SandboxLevel.KUBERNETES:
        if (config.scope != SandboxScope.SYSTEM or config.runtime_backend is None
                or config.workspace_access is None or config.owner is None or config.system_profile is None
                or config.extra_kwargs.get("workspace_root") != str(config.workspace_access.owner_root)):
            raise ValueError("Unverified Kubernetes owner")
        config.system_profile.validate_config(config)
    elif config.extra_kwargs or not environment.NEXENT_SANDBOX_DOCKER_WORKSPACE_SOURCE:
        raise ValueError("Missing verified Docker bind source")
    writable = grant.access in ("write", "python")
    if agent.sandbox_policy and writable and agent.sandbox_policy.get("shell_write_enabled") is not True:
        raise ValueError("Agent sandbox policy does not permit Shell writes")
    path = Path(workspace_path)
    # Storage is handled once by the run finalizer, never by a separate kernel sync.
    config.auto_sync_outputs = False
    agent.enable_planning = False
    agent.sandbox_policy = {**(agent.sandbox_policy or {}), "shell_policy": config.shell_policy.value,
                            "shell_write_enabled": writable}
    upload_description_en, upload_description_zh = system_tool_description(
        read_system_tool_descriptions(actor.tenant_id), "upload_to_s3",
    )
    agent.tools = [
        build_sandbox_command_tool_config(),
        ToolConfig(name="upload_to_s3", class_name="UploadToS3Tool", source="builtin", usage="builtin",
                   description=upload_description_en, description_zh=upload_description_zh,
                   params={"workspace_path": str(path)}, metadata={
                       "minio_client": storage, "tenant_id": actor.tenant_id, "user_id": actor.user_id,
                       "run_id": run_id, "workspace_path": str(path),
                   }),
    ]

    def still_granted(info):
        current = info.agent_config
        identity = (info.tenant_id, current.agent_id, current.version_no)
        return (identity == (grant.tenant_id, grant.agent_id, grant.version_no)
                and info.user_id == actor.user_id and info.workspace_run_id == run_id
                and info.workspace_path == str(path) and environment.NEXENT_SANDBOX_SHELL_POLICY == "restricted"
                and _grants(environment.NEXENT_SANDBOX_SHELL_GRANTS or "[]").get(identity) == grant)

    return CommandAccess(ShellAccess(grant.access), still_granted, str(path))


def release_turn(info):
    """Release only the verified run directory, and never an unresolved execution."""
    from nexent.core.agents.resources.workspace import cleanup_run_workspace

    binding = info._sandbox_commands
    if not isinstance(binding, CommandAccess):
        return
    state = info.sandbox_config.task_state
    if state is None or state.root is not info:
        return
    state.close()
    path = Path(binding.workspace_path)
    if not info._retain_workspace and info.workspace_path == binding.workspace_path and path.resolve() == path:
        cleanup_run_workspace(str(path), info.workspace_run_id)
