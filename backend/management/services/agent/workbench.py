# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Resolve Workbench declarations into immutable, request-scoped runtime overlays."""

from __future__ import annotations

import shutil
import tempfile
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple
from nexent.core.agents.contracts.config import AgentConfig

from contracts.constants.environment import ENABLE_AGENT_WORKBENCH
from contracts.agent.requests import AgentRequest, WorkbenchSessionConfig
from agentos.identity import ServicePrincipal
from permission.authorization.workbench_plan import (
    ResolvedAgentPlan,
    ResolvedSkillMount,
    RootRuntimeOverlay,
    RuntimeAgentIdentity,
    bind_workbench_skill_tools,
    create_workbench_plan,
    read_shared_workbench_records,
    resolve_runtime_workbench_plan,
    resolve_workbench_agent_mounts,
)
from permission.authorization.tool_access import load_tool_denylist
from tools.skill.execution import model_readable_skill_files
from infrastructure.workbench_credentials import (
    conversation_mount_scope, open_workbench_config, prepare_workbench_config_input, public_workbench_config,
)
from infrastructure.official_skill_packages import OFFICIAL_EMAIL_PACKAGE
from permission.authorization.workbench_skills import (
    resolve_skill_config, select_workbench_skill_ids, workbench_email_mount, workbench_shared_tool,
)
from contracts.constants.constants import (
    ASSET_OWNER_TENANT_ID,
    CAN_EDIT_ALL_USER_ROLES,
    PERMISSION_PRIVATE,
)
from contracts.errors.exceptions import (
    RuntimeMetadataVersionConflict,
    ValidationError,
    WorkbenchConfigVersionConflict,
    WorkbenchError,
)
from contracts.knowledge.scope import ConversationKnowledgeScopeRequest
from contracts.access.roles import has_any_role
from management.services.agent.preparation.config_clone import clone_runtime_config
from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id
from management.db.identity.group import query_group_ids_by_user
from permission.authorization.agent_debug import require_agent_runnable
from infrastructure.rdb.account_access import get_user_role_by_tenant
from management.db.skill import repository as skill_db
from management.db.tool.repository import query_tools_by_ids
from management.services.agent.system.provider import (
    system_agent_provider,
)
from management.services.knowledge_base.scope import (
    ResolvedKnowledgeScope,
    get_agent_knowledge_capabilities,
    resolve_executable_knowledge_scope,
    resolve_root_version,
)
from management.services.skill.permission import skill_access_map
from management.services.skill.service import SkillService


@dataclass(frozen=True)
class RuntimeRootDescriptor:
    """Executable root contract shared by persisted and external system roots."""

    identity: RuntimeAgentIdentity
    agent_config: AgentConfig


@dataclass(frozen=True)
class PreparedWorkbench:
    config: WorkbenchSessionConfig
    plan: ResolvedAgentPlan
    previous_version: int
    version: int
    knowledge: ResolvedKnowledgeScope | None = None
    knowledge_tools: list[dict[str, Any]] | None = None


@dataclass(frozen=True)
class ResolvedAgentTree:
    root: RuntimeRootDescriptor
    overlay: RootRuntimeOverlay
    root_skills: Tuple[ResolvedSkillMount, ...]
    knowledge_tree: Tuple[Mapping[str, Any], ...] = ()


class RuntimeAgentTreeComposer:
    """Compose cloned child configs into a request-scoped root."""

    def compose(
        self,
        root: AgentConfig,
        children: list[AgentConfig] | tuple[AgentConfig, ...],
    ) -> AgentConfig:
        composed = clone_runtime_config(root)
        composed.worker_agents = [clone_runtime_config(child) for child in children]
        return composed


_MAX_SKILL_SNAPSHOT_FILES = 256
_MAX_SKILL_SNAPSHOT_BYTES = 16 * 1024 * 1024


def _capture_skill_file_snapshot(
    skill_name: str,
    tenant_id: str,
) -> Tuple[Tuple[str, bytes], ...]:
    """Capture a bounded immutable file set and remove the temporary source copy."""
    loaded = SkillService(tenant_id=tenant_id).load_skill_directory(skill_name)
    directory = loaded.get("directory") if isinstance(loaded, dict) else None
    if not directory:
        raise WorkbenchError("RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE")
    root = Path(directory).resolve()
    temp_root = Path(tempfile.gettempdir()).resolve()
    if (
        not root.is_relative_to(temp_root)
        or not root.name.startswith(f"skill_{skill_name}_")
    ):
        raise WorkbenchError("RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE")
    files: list[Tuple[str, bytes]] = []
    total_bytes = 0
    try:
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            relative = path.resolve().relative_to(root).as_posix()
            content = path.read_bytes()
            total_bytes += len(content)
            if (
                len(files) >= _MAX_SKILL_SNAPSHOT_FILES
                or total_bytes > _MAX_SKILL_SNAPSHOT_BYTES
            ):
                raise WorkbenchError("RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE")
            files.append((relative, content))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    if not any(path == "SKILL.md" for path, _content in files):
        raise WorkbenchError("RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE")
    return tuple(files)


def _resolve_skill_mounts(
    mounts: Tuple[Mapping[str, Any], ...],
    tenant_id: str,
    published_instances: Tuple[Mapping[str, Any], ...] = (),
    user_id: Optional[str] = None,
    published_tenant_id: Optional[str] = None,
) -> Tuple[ResolvedSkillMount, ...]:
    if not mounts and not published_instances:
        return ()
    runtime_mounts = {int(mount["skill_id"]): mount.get("config_values") or {} for mount in mounts}
    published, shared_bindings = {}, {}
    for instance in published_instances:
        skill_id = int(instance["skill_id"])
        published.setdefault(skill_id, instance.get("config_values") or {})
        if instance.get("uses_shared_tool_config"):
            shared_bindings[skill_id] = instance.get("selected_tool_ids")

    candidates: Dict[int, tuple[Dict[str, Any], str]] = {}
    for skill_id in dict.fromkeys([*published, *runtime_mounts]):
        resource_owner = (published_tenant_id or tenant_id) if skill_id in published else tenant_id
        skill = skill_db.get_skill_by_id(skill_id, resource_owner)
        if skill is None:
            raise WorkbenchError("RUNTIME_SKILL_FORBIDDEN", status_code=403)
        candidates[skill_id] = skill, resource_owner

    # A default skill the platform published on the Workbench root stays
    # available to every member of the tenant. Every other mounted skill needs
    # a grant for the caller; access comes from the unified grant table.
    platform_defaults = {
        skill_id for skill_id in published if candidates[skill_id][1] == ASSET_OWNER_TENANT_ID
    }
    mounted = [skill for skill_id, (skill, _) in candidates.items() if skill_id not in platform_defaults]
    if user_id and mounted:
        access = skill_access_map(mounted, user_id=user_id, tenant_id=tenant_id)
        if any(skill.get("skill_id") not in access for skill in mounted):
            raise WorkbenchError("RUNTIME_SKILL_FORBIDDEN", status_code=403)

    names = {skill_id: str(skill.get("name") or skill_id) for skill_id, (skill, _) in candidates.items()}
    resolved = []
    for skill_id in select_workbench_skill_ids(names, runtime_mounts):
        skill, resource_owner = candidates[skill_id]
        tool_ids = tuple(int(value) for value in skill.get("tool_ids") or [])
        if skill.get("source") == "official" and skill.get("name") == OFFICIAL_EMAIL_PACKAGE:
            definitions = [tool for tool in query_tools_by_ids(list(tool_ids))
                           if tool.get("author") == resource_owner and tool.get("source") == "local"
                           and tool.get("is_available") is True and tool.get("tool_id") in tool_ids]
            shared = workbench_email_mount(
                definitions, runtime_mounts.get(skill_id), shared_bindings.get(skill_id), skill_id in shared_bindings,
            )
            tool_ids = tuple(sorted(int(key) for key in shared["operations"]))
        else:
            shared = workbench_shared_tool(
                skill.get("config_source") == "tool",
                tool_ids, runtime_mounts.get(skill_id), skill_id in shared_bindings,
            )
        config_values = {} if shared else resolve_skill_config(
            skill.get("config_schemas") or [],
            skill.get("config_values") or {},
            published.get(skill_id, {}),
            runtime_mounts.get(skill_id, {}),
            skill_name=names[skill_id] if skill.get("source") == "official" else None,
        )
        resolved.append(
            ResolvedSkillMount(
                skill_id=skill_id,
                name=names[skill_id],
                description=str(skill.get("description") or ""),
                tool_ids=tool_ids,
                config_values=config_values,
                files=tuple(model_readable_skill_files(
                    dict(_capture_skill_file_snapshot(names[skill_id], resource_owner)), shared=bool(shared),
                ).items()),
                shared_tool=shared,
            )
        )
    resolved = bind_workbench_skill_tools(resolved, tenant_id, query_tools_by_ids)
    if any(skill.shared_tool for skill in resolved):
        policy = load_tool_denylist(tenant_id)
        for skill in resolved:
            if skill.shared_tool:
                for definition in skill.tool_definitions:
                    if (definition.get("author") != candidates[skill.skill_id][1]
                            or definition.get("source") != "local" or policy.blocks_skill(skill.name, skill.skill_id)
                            or policy.blocks(definition.get("name"), definition["tool_id"])):
                        raise WorkbenchError("RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE")
    return resolved


def build_workbench_main_profile(tenant_id: str) -> Dict[str, Any]:
    """Return public presentation metadata for the tenant system root."""
    ref = system_agent_provider.get_workbench_main_ref(tenant_id)
    skills = SkillService(tenant_id=ref.tenant_id).get_enabled_skills_for_agent(
        agent_id=ref.agent_id, tenant_id=ref.tenant_id, version_no=ref.version_no,
    )
    return {
        "agent_id": ref.agent_id,
        "version_no": ref.version_no,
        "display_name": "Nexent Workbench",
        "default_skill_resources": [
            {
                "skill_id": int(skill["skill_id"]),
                "name": str(skill.get("name") or skill["skill_id"]),
                "description": str(skill.get("description") or ""),
            }
            for skill in skills
        ],
    }


class RuntimeMountService:
    """Compile an already-authorized executable root without repository access."""

    def resolve_knowledge(
        self,
        tree: ResolvedAgentTree,
        *,
        tenant_id: str,
        user_id: str,
    ) -> tuple[ResolvedAgentTree, ResolvedKnowledgeScope]:
        """Resolve resource access for an executable root without loading Agent records.

        Callers consume the returned tree and scope summary before starting a
        model. Resource checks are separate from the pure root compilation.
        """

        scope = ConversationKnowledgeScopeRequest.model_validate(dict(tree.overlay.knowledge_scope or {}))
        compiled, resolution = resolve_executable_knowledge_scope(
            tree.root.agent_config, scope, tenant_id=tenant_id, user_id=user_id,
        )
        return replace(tree, root=replace(tree.root, agent_config=compiled)), resolution

    def resolve_root(
        self,
        root: RuntimeRootDescriptor,
        overlay: RootRuntimeOverlay,
        *,
        resolved_skills: Tuple[ResolvedSkillMount, ...] = (),
        knowledge_tree: Tuple[Mapping[str, Any], ...] = (),
    ) -> ResolvedAgentTree:
        agent_config = clone_runtime_config(root.agent_config)
        identity = root.identity
        agent_config.agent_id = identity.agent_id
        agent_config.version_no = identity.version_no
        agent_config.invocation_name = identity.invocation_name
        agent_config.runtime_ref = identity.runtime_ref
        agent_config.display_name = identity.display_name
        agent_config.origin = identity.origin
        return ResolvedAgentTree(
            root=RuntimeRootDescriptor(
                identity=identity,
                agent_config=agent_config,
            ),
            overlay=RootRuntimeOverlay(
                model_id=overlay.model_id,
                requested_output_tokens=overlay.requested_output_tokens,
                skill_mounts=tuple(deepcopy(dict(item)) for item in overlay.skill_mounts),
                knowledge_scope=(
                    deepcopy(dict(overlay.knowledge_scope))
                    if overlay.knowledge_scope is not None
                    else None
                ),
            ),
            root_skills=tuple(deepcopy(resolved_skills)),
            knowledge_tree=tuple(deepcopy(knowledge_tree)),
        )


def compile_runtime_mount_plan(
    plan: ResolvedAgentPlan,
    agent_config: AgentConfig,
) -> ResolvedAgentTree:
    """Compile one request-local executable tree from the authorized plan."""
    return RuntimeMountService().resolve_root(
        RuntimeRootDescriptor(identity=plan.root.identity, agent_config=agent_config),
        plan.overlay,
        resolved_skills=plan.root_skills,
        knowledge_tree=plan.knowledge_tree,
    )


def attach_runtime_knowledge_tree(
    plan: ResolvedAgentPlan,
    knowledge_tree: list[Mapping[str, Any]],
) -> ResolvedAgentPlan:
    """Return a plan carrying the immutable knowledge projection for this run."""
    return replace(
        plan,
        knowledge_tree=tuple(deepcopy(dict(node)) for node in knowledge_tree),
    )


def resolve_workbench_config(
    config: WorkbenchSessionConfig,
    *,
    tenant_id: str,
    is_debug: bool = False,
    user_id: Optional[str] = None,
) -> tuple[WorkbenchSessionConfig, ResolvedAgentPlan]:
    """Lock the root version and compile the canonical Workbench declaration."""

    canonical, child_mounts = resolve_workbench_agent_mounts(
        config, tenant_id=tenant_id, is_debug=is_debug,
        resolve_version=resolve_root_version, read_agent=search_agent_info_by_agent_id,
        authorize=(lambda snapshot: authorize_workbench_agent(snapshot, user_id, tenant_id)) if user_id else None,
    )
    try:
        system_ref = system_agent_provider.get_workbench_main_ref(tenant_id)
        snapshot = deepcopy(
            search_agent_info_by_agent_id(
                system_ref.agent_id,
                tenant_id,
                system_ref.version_no,
            )
        )
    except Exception as exc:
        raise WorkbenchError("WORKBENCH_SYSTEM_AGENT_UNAVAILABLE", status_code=503) from exc
    if snapshot.get("enabled") is False:
        raise WorkbenchError("WORKBENCH_SYSTEM_AGENT_UNAVAILABLE", status_code=503)
    snapshot["skill_instances"] = skill_db.search_skills_for_agent(
        agent_id=system_ref.agent_id, tenant_id=system_ref.tenant_id, version_no=system_ref.version_no,
    )
    return canonical, create_workbench_plan(
        canonical, snapshot, system_ref.agent_id, system_ref.version_no, child_mounts,
        _resolve_skill_mounts(
            tuple(value.model_dump(mode="json") for value in canonical.skill_mounts),
            tenant_id, tuple(snapshot.get("skill_instances") or []),
            user_id=user_id, published_tenant_id=system_ref.tenant_id,
        ),
    )


def authorize_workbench_agent(
    snapshot: Mapping[str, Any], user_id: str, tenant_id: Optional[str] = None
) -> None:
    """Apply the Agent grant before resolving resources; an invisible Agent cannot run.

    The caller's roles are read within the tenant that owns the Agent (``tenant_id``
    when supplied, else the snapshot), so a role held in another tenant grants nothing.
    """
    require_agent_runnable(
        snapshot,
        user_id=user_id,
        user_role=get_user_role_by_tenant(
            user_id=user_id, tenant_id=tenant_id or snapshot.get("tenant_id") or ""
        ),
    )


def build_workbench_capability_preview(
    *,
    agent_id: int,
    version_no: Optional[int],
    tenant_id: str,
    user_id: str,
) -> Dict[str, Any]:
    locked_version = resolve_root_version(agent_id, tenant_id, version_no, False)
    if locked_version <= 0:
        raise WorkbenchError("AGENT_VERSION_UNAVAILABLE")
    try:
        snapshot = search_agent_info_by_agent_id(agent_id, tenant_id, locked_version)
    except ValueError as exc:
        raise WorkbenchError("AGENT_VERSION_UNAVAILABLE") from exc
    authorize_workbench_agent(snapshot, user_id, tenant_id)
    if snapshot.get("enabled") is False:
        raise WorkbenchError("AGENT_NOT_RUNNABLE")
    capabilities = get_agent_knowledge_capabilities(
        agent_id=agent_id,
        tenant_id=tenant_id,
        version_no=locked_version,
        user_id=user_id,
    )
    locked_version = int(capabilities["version_no"])
    if locked_version <= 0:
        raise ValidationError("The selected Agent has no published version")
    default_skills = SkillService(tenant_id=tenant_id).get_enabled_skills_for_agent(
        agent_id=agent_id,
        tenant_id=tenant_id,
        version_no=locked_version,
    )
    # Every default skill of the root must be one the caller holds a grant for.
    authorized_skills = [
        skill_db.get_skill_by_id(int(skill["skill_id"]), tenant_id) for skill in default_skills
    ]
    access = skill_access_map(
        [skill for skill in authorized_skills if skill], user_id=user_id, tenant_id=tenant_id
    )
    for skill in authorized_skills:
        if not skill or skill.get("skill_id") not in access:
            raise WorkbenchError("RUNTIME_SKILL_FORBIDDEN", status_code=403)
    return {
        "agent_id": int(agent_id),
        "version_no": locked_version,
        "display_name": str(snapshot.get("display_name") or snapshot.get("name") or ""),
        "default_skill_mounts": [
            {
                "skill_id": int(skill["skill_id"]),
                "config_values": deepcopy(skill.get("config_values") or {}),
            }
            for skill in default_skills
        ],
        "default_skill_resources": [
            {
                "skill_id": int(skill["skill_id"]),
                "name": str(skill.get("name") or skill["skill_id"]),
                "description": str(skill.get("description") or ""),
            }
            for skill in default_skills
        ],
        "knowledge": capabilities,
    }


def assert_workbench_version(
    conversation: Mapping[str, Any],
    expected_version: Optional[int],
) -> None:
    current_version = int(conversation.get("workbench_config_version") or 0)
    if expected_version is None or int(expected_version) != current_version:
        raise WorkbenchConfigVersionConflict(
            current_version,
            public_workbench_config(conversation.get("workbench_config")),
        )


def prepare_portable_workbench(
    request: AgentRequest, conversation: Mapping[str, Any] | None, user_id: str, tenant_id: str,
) -> PreparedWorkbench | None:
    from management.services.model.run.controls import validate_agent_model_selection

    if not ENABLE_AGENT_WORKBENCH:
        raise WorkbenchError("WORKBENCH_DISABLED", status_code=404)
    validate_agent_model_selection(request, tenant_id, search_agent_info_by_agent_id)
    stored = conversation.get("workbench_config") if conversation is not None else None
    previous_version = 0
    if conversation is not None:
        assert_workbench_version(conversation, request.expected_workbench_config_version)
        previous_version = int(conversation.get("workbench_config_version") or 0)
        metadata_version = int(conversation.get("runtime_metadata_version") or 0)
        if request.metadata is not None and request.expected_metadata_version not in (None, metadata_version):
            raise RuntimeMetadataVersionConflict(metadata_version)
    scope = conversation_mount_scope(user_id, (conversation or {}).get("conversation_id", request.conversation_id))
    requested = prepare_workbench_config_input(
        request.workbench.model_dump(mode="json") if request.workbench is not None else None, stored, scope,
    )
    if requested is None:
        raise ValidationError("Workbench configuration is required")
    canonical, plan = resolve_runtime_workbench_plan(
        WorkbenchSessionConfig.model_validate(requested), ServicePrincipal(user_id, tenant_id),
    )
    version = previous_version + int(canonical.model_dump(mode="json") != open_workbench_config(stored, scope))
    if canonical.knowledge_scope is None:
        return PreparedWorkbench(canonical, plan, previous_version, version)

    knowledge, tools = resolve_workbench_knowledge(canonical, plan, request, user_id, tenant_id)
    return PreparedWorkbench(canonical, plan, previous_version, version, knowledge, tools)


def resolve_workbench_knowledge(
    canonical: WorkbenchSessionConfig, plan: ResolvedAgentPlan, request: AgentRequest, user_id: str, tenant_id: str,
) -> tuple[ResolvedKnowledgeScope, list[dict[str, Any]]]:
    from management.services.knowledge_base.mount import mount_knowledge_records
    from management.services.knowledge_base.scope import resolve_knowledge_scope, snapshot_runtime_knowledge_tree

    root = plan.root.identity
    # Workbench scopes apply only to the root, even when the run has mounted Agents.
    tree = snapshot_runtime_knowledge_tree(int(root.agent_id), tenant_id, int(root.version_no))[:1]
    records = read_shared_workbench_records(plan, tenant_id)
    tools = mount_knowledge_records(tree[0]["tools"] if records is None else records, canonical.knowledge_scope, tenant_id)
    tree[0]["tools"] = tools
    knowledge = resolve_knowledge_scope(
        scope=canonical.knowledge_scope, agent_id=int(root.agent_id), tenant_id=tenant_id, user_id=user_id,
        version_no=root.version_no, is_debug=bool(request.is_debug),
        request_tool_params=request.tool_params, runtime_agent_tree=tree,
    )
    return knowledge, tools


def resolve_skill_mounts(lookup, actor):
    """Debug grants and published agent versions have separate sources of authority."""
    from agentos.protocol import WorkbenchDebugSkillLookup
    from infrastructure.rdb.workbench_mounts import read_workbench_skill_mounts
    from infrastructure.redis.workbench_debug_grant import read_workbench_debug_grant

    if isinstance(lookup, WorkbenchDebugSkillLookup):
        return read_workbench_debug_grant(lookup, actor)
    return read_workbench_skill_mounts(lookup, actor.user_id, actor.tenant_id)
