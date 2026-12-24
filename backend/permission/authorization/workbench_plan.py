# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve a Workbench declaration into a tenant-authorized, immutable run plan."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import cache
from typing import Any

from contracts.agent.requests import WorkbenchSessionConfig
from contracts.constants.constants import (
    ASSET_OWNER_TENANT_ID,
    CAN_EDIT_ALL_USER_ROLES,
    PERMISSION_PRIVATE,
)
from contracts.errors.exceptions import WorkbenchError
from contracts.access.roles import has_any_role

from agentos.identity import ServicePrincipal
from infrastructure.rdb.account_access import (
    get_user_role_by_tenant,
    query_group_ids_by_user_in_tenant,
)
from infrastructure.rdb.agent_snapshot_records import (
    query_current_version_no,
    search_agent_info_by_agent_id,
)
from infrastructure.rdb.workbench_skill_records import (
    read_published_workbench_main,
    read_workbench_tool_definitions,
    resolve_workbench_skill_rows,
)
from tools.skill.execution import capture_skill_files, model_readable_skill_files
from permission.authorization.workbench_skills import _to_group_id_set, mount_overrides


@dataclass(frozen=True)
class RuntimeAgentIdentity:
    runtime_ref: str
    agent_id: int | str | None
    version_no: int | None
    invocation_name: str
    display_name: str
    origin: str


@dataclass(frozen=True)
class PublishedRootDescriptor:
    """Authorized immutable input used only by the persisted-root preparation step."""

    identity: RuntimeAgentIdentity
    published_snapshot: Mapping[str, Any]


@dataclass(frozen=True)
class RootRuntimeOverlay:
    model_id: int | None
    requested_output_tokens: int | None
    skill_mounts: tuple[Mapping[str, Any], ...]
    knowledge_scope: Mapping[str, Any] | None


@dataclass(frozen=True)
class ResolvedSkillMount:
    skill_id: int
    name: str
    description: str
    tool_ids: tuple[int, ...]
    config_values: Mapping[str, Any]
    tool_definitions: tuple[Mapping[str, Any], ...] = ()
    files: tuple[tuple[str, bytes], ...] = ()
    shared_tool: Mapping[str, Any] | None = None
    owner_tenant_id: str | None = None


@dataclass(frozen=True)
class ResolvedAgentPlan:
    root: PublishedRootDescriptor
    overlay: RootRuntimeOverlay
    root_skills: tuple[ResolvedSkillMount, ...]
    child_mounts: tuple[RuntimeAgentIdentity, ...] = ()
    knowledge_tree: tuple[Mapping[str, Any], ...] = ()


def resolve_workbench_agent_mounts(config, *, tenant_id, is_debug, resolve_version, read_agent, authorize=None):
    """Freeze exact child versions and enforce access before building a root plan."""
    if config.mode in {"skill_create", "agent_create"}:
        raise WorkbenchError("WORKBENCH_MODE_RESOURCE_CONFLICT")
    resolved_mounts = []
    child_identities: list[RuntimeAgentIdentity] = []
    for mount in config.agent_mounts:
        resolved_version = resolve_version(
            mount.agent_id,
            tenant_id,
            mount.version_no,
            is_debug,
        )
        if not is_debug and resolved_version <= 0:
            raise WorkbenchError("AGENT_VERSION_UNAVAILABLE")
        try:
            selected_snapshot = deepcopy(
                read_agent(
                    mount.agent_id, tenant_id, resolved_version
                )
            )
        except ValueError as exc:
            raise WorkbenchError("AGENT_VERSION_UNAVAILABLE") from exc
        if authorize is not None:
            authorize(selected_snapshot)
        if selected_snapshot.get("enabled") is False:
            raise WorkbenchError("AGENT_NOT_RUNNABLE")
        if selected_snapshot.get("system_key") is not None:
            raise WorkbenchError("AGENT_NOT_RUNNABLE", status_code=403)
        # Version zero is a resolved draft reference and is never accepted from public input.
        resolved_mounts.append(mount.model_copy(update={"version_no": resolved_version}))
        child_identities.append(
            RuntimeAgentIdentity(
                runtime_ref=f"agent:{mount.agent_id}:v{resolved_version}",
                agent_id=mount.agent_id,
                version_no=resolved_version,
                invocation_name=f"agent_{mount.agent_id}_v{resolved_version}",
                display_name=str(
                    selected_snapshot.get("display_name")
                    or selected_snapshot.get("name")
                    or mount.agent_id
                ),
                origin="PERSISTED",
            )
        )

    canonical = config.model_copy(update={"agent_mounts": resolved_mounts})
    return canonical, tuple(child_identities)


def create_workbench_plan(canonical, snapshot, agent_id, version_no, child_mounts, root_skills) -> ResolvedAgentPlan:
    """Assemble a plan from already authorized descriptors and snapshot files."""
    root_identity = RuntimeAgentIdentity(
        runtime_ref=f"agent:{agent_id}:v{version_no}",
        agent_id=agent_id,
        version_no=version_no,
        invocation_name="workbench_main",
        display_name="智能工作台",
        origin="SYSTEM",
    )
    root = PublishedRootDescriptor(
        identity=root_identity,
        published_snapshot=deepcopy(snapshot),
    )
    overlay = RootRuntimeOverlay(
        model_id=None,
        requested_output_tokens=canonical.requested_output_tokens,
        skill_mounts=tuple(
            value.model_dump(mode="json") for value in canonical.skill_mounts
        ),
        knowledge_scope=(
            canonical.knowledge_scope.model_dump(mode="json")
            if canonical.knowledge_scope is not None
            else None
        ),
    )
    return ResolvedAgentPlan(root=root, overlay=overlay, root_skills=tuple(root_skills), child_mounts=child_mounts)


def bind_workbench_skill_tools(resolved, tenant_id, read_tools) -> tuple[ResolvedSkillMount, ...]:
    """Freeze available tool definitions and reject conflicting Skill configurations."""
    tool_ids = sorted({tool_id for skill in resolved for tool_id in skill.tool_ids})
    definitions = {int(tool["tool_id"]): deepcopy(tool) for tool in read_tools(tool_ids)} if tool_ids else {}
    tool_names: dict[str, int] = {}
    for tool_id in tool_ids:
        tool = definitions.get(tool_id)
        if not tool or tool.get("is_available") is not True or str(tool.get("author")) not in (tenant_id, ASSET_OWNER_TENANT_ID):
            raise WorkbenchError("RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE")
        tool_name = str(tool.get("name") or tool.get("class_name") or "")
        if tool_name and tool_name in tool_names and tool_names[tool_name] != tool_id:
            raise WorkbenchError("RUNTIME_SKILL_TOOL_CONFLICT")
        if tool_name:
            tool_names[tool_name] = tool_id
        values: dict[str, Any] = {}
        parameter_names = {param.get("name") for param in tool.get("params") or []}
        for skill in resolved:
            if tool_id not in skill.tool_ids:
                continue
            config = mount_overrides(skill.shared_tool, tool_id) if skill.shared_tool else skill.config_values
            for name, value in config.items():
                if name not in parameter_names:
                    continue
                if name in values and values[name] != value:
                    raise WorkbenchError("RUNTIME_SKILL_TOOL_CONFLICT")
                values[name] = value
    return tuple(replace(skill, tool_definitions=tuple(deepcopy(definitions[tool_id]) for tool_id in skill.tool_ids)) for skill in resolved)


def resolve_runtime_workbench_plan(
    config: WorkbenchSessionConfig, actor: ServicePrincipal, *, is_debug: bool = False, capture_files=None,
) -> tuple[WorkbenchSessionConfig, ResolvedAgentPlan]:
    """Resolve all Agent and Skill mounts using the Runtime-accessible catalogs."""
    tenant = actor.tenant_id
    @cache
    def access():
        return get_user_role_by_tenant(actor.user_id, tenant), set(query_group_ids_by_user_in_tenant(actor.user_id, tenant))

    def authorize(snapshot):
        if snapshot.get("created_by") == actor.user_id:
            return
        role, groups = access()
        if has_any_role(role, CAN_EDIT_ALL_USER_ROLES):
            return
        if snapshot.get("ingroup_permission") == PERMISSION_PRIVATE or not groups.intersection(
            _to_group_id_set(snapshot.get("group_ids")),
        ):
            raise WorkbenchError("AGENT_NOT_RUNNABLE", status_code=403)

    canonical, children = resolve_workbench_agent_mounts(
        config, tenant_id=tenant, is_debug=is_debug,
        resolve_version=_resolve_version, read_agent=search_agent_info_by_agent_id, authorize=authorize,
    )
    root = read_published_workbench_main()
    if root is None:
        raise WorkbenchError("WORKBENCH_SYSTEM_AGENT_UNAVAILABLE", status_code=503)
    agent_id, version = root["agent_id"], root["version_no"]
    mounts = {mount.skill_id: mount.config_values for mount in canonical.skill_mounts}
    rows = resolve_workbench_skill_rows(agent_id, version, actor, mounts)
    if rows is None:
        raise WorkbenchError("RUNTIME_SKILL_FORBIDDEN", status_code=403)
    skills = []
    for row in rows.values():
        try:
            files = model_readable_skill_files(
                (capture_files or capture_skill_files)(row["owner_tenant_id"], row["name"]),
                shared=bool(row.get("shared_tool")),
            )
        except (ValueError, OSError) as exc:
            raise WorkbenchError("RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE") from exc
        skills.append(ResolvedSkillMount(
            skill_id=row["skill_id"], name=row["name"], description=row["description"],
            tool_ids=tuple(row["tool_ids"]), config_values=row["config"], files=tuple(sorted(files.items())),
            shared_tool=row.get("shared_tool"), owner_tenant_id=row["owner_tenant_id"],
        ))
    skills = bind_workbench_skill_tools(skills, tenant, lambda ids: read_workbench_tool_definitions(ids, tenant))
    return canonical, create_workbench_plan(canonical, root, agent_id, version, children, skills)


def _resolve_version(agent_id: int, tenant_id: str, requested: int | None, is_debug: bool) -> int:
    if requested is not None:
        return requested
    return 0 if is_debug else query_current_version_no(agent_id, tenant_id) or 0


def runtime_skill_snapshot(tree) -> list[dict[str, Any]]:
    return [
        {
            "skill_id": skill.skill_id,
            "name": skill.name,
            "description": skill.description,
            "tool_ids": list(skill.tool_ids),
            "config_values": deepcopy(dict(skill.config_values)),
            "tool_definitions": [deepcopy(dict(tool)) for tool in skill.tool_definitions],
            "files": [(path, bytes(content)) for path, content in skill.files],
            **({"shared_tool": deepcopy(dict(skill.shared_tool))} if skill.shared_tool else {}),
        }
        for skill in tree.root_skills
    ]


def read_shared_workbench_records(plan: ResolvedAgentPlan, tenant_id: str) -> list[dict] | None:
    """Provide resolved root Tool defaults to the knowledge authorization layer when shared mounts participate."""
    if not any(skill.shared_tool for skill in plan.root_skills):
        return None
    from tools.snapshot.bindings import merge_workbench_tool_records
    from infrastructure.rdb.agent_tool_records import read_agent_tools

    root = plan.root.identity
    return merge_workbench_tool_records(
        read_agent_tools(root.agent_id, tenant_id, version_no=root.version_no), runtime_skill_snapshot(plan),
    )
