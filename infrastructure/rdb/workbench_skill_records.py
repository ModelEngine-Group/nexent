# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read tenant Skill and tool catalog records for verified Workbench mounts."""

from contextlib import nullcontext

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from contracts.errors.exceptions import ValidationError, WorkbenchError
from sqlalchemy import and_, or_, select, text, tuple_
from sqlalchemy.orm import aliased

from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.account_access import (
    get_user_role_by_tenant,
    query_group_ids_by_user_in_tenant,
)
from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_state import tenant_membership_matches
from infrastructure.rdb.mcp_execution_records import ToolInfo, ToolInstance
from infrastructure.rdb.orm import as_dict
from infrastructure.rdb.skill_execution_records import (
    SkillInfo,
    SkillInstance,
    SkillToolRelation,
)
from infrastructure.resource_denylist import load_tool_denylist
from infrastructure.skill_execution import merge_skill_tool_parameters
from infrastructure.workbench_skill_execution import (
    can_view_skill,
    resolve_skill_config,
    select_workbench_skill_ids,
    trusted_official_skill,
    workbench_email_mount,
    workbench_shared_tool,
    workbench_tool_params,
)
from infrastructure.official_skill_packages import OFFICIAL_EMAIL_PACKAGE

_PUBLISHED_WORKBENCH = text("""
    SELECT 1 FROM nexent.ag_tenant_agent_t
    WHERE agent_id = :agent_id AND version_no = :version_no AND version_no > 0
      AND tenant_id = :owner AND system_key = 'workbench_main'
      AND agent_origin = 'SYSTEM' AND delete_flag = 'N' AND enabled IS NOT FALSE
""")


def read_published_workbench_main() -> dict | None:
    """Read the platform release named by the draft's current version pointer in one query."""
    draft, published = aliased(AgentInfo), aliased(AgentInfo)
    statement = select(published).join(draft, draft.agent_id == published.agent_id).where(
        draft.tenant_id == ASSET_OWNER_TENANT_ID, draft.system_key == "workbench_main",
        draft.agent_origin == "SYSTEM", draft.version_no == 0, draft.delete_flag == "N",
        draft.enabled.is_not(False),
        published.tenant_id == ASSET_OWNER_TENANT_ID, published.system_key == draft.system_key,
        published.agent_origin == "SYSTEM", published.version_no == draft.current_version_no,
        published.version_no > 0, published.delete_flag == "N", published.enabled.is_not(False),
    )
    with get_db_session() as session:
        row = session.scalar(statement)
        return as_dict(row) if row is not None else None


def read_workbench_tool_definitions(tool_ids: list[int], tenant_id: str) -> list[dict]:
    """Read current definitions only for this tenant and the platform catalog."""
    tool = ToolInfo
    with get_db_session() as session:
        rows = session.scalars(select(tool).where(
            tool.tool_id.in_(tool_ids), tool.author.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
            tool.delete_flag == "N", tool.is_available.is_(True),
        ))
        return [as_dict(row) for row in rows]


def read_workbench_skill_rows(
    agent_id: int, agent_version: int, actor: ServicePrincipal, mounts: dict[int, dict], ids: set[int] | None = None,
) -> dict[int, dict]:
    """Recompute the root Skill configuration for the exact signed Workbench revision."""
    return resolve_workbench_skill_rows(agent_id, agent_version, actor, mounts, expected_ids=ids) or {}


def resolve_workbench_skill_rows(
    agent_id: int, agent_version: int, actor: ServicePrincipal, mounts: dict[int, dict], *,
    expected_ids: set[int] | None = None,
) -> dict[int, dict] | None:
    """Resolve an authorized plan, distinguishing an empty selection from a denied mount."""
    with get_db_session() as session:
        if not tenant_membership_matches(session, actor.user_id, actor.tenant_id):
            return None
        if session.scalar(_PUBLISHED_WORKBENCH, {
            "agent_id": agent_id, "version_no": agent_version, "owner": ASSET_OWNER_TENANT_ID,
        }) is None:
            return None
        published, shared_bindings = {}, {}
        for skill_id, values, shared, selected_ids in session.execute(select(
            SkillInstance.skill_id, SkillInstance.config_values, SkillInstance.uses_shared_tool_config,
            SkillInstance.selected_tool_ids,
        ).where(
            SkillInstance.agent_id == agent_id, SkillInstance.version_no == agent_version,
            SkillInstance.tenant_id == ASSET_OWNER_TENANT_ID, SkillInstance.enabled.is_(True),
            SkillInstance.delete_flag != "Y",
        )):
            if skill_id in published:
                return None
            published[skill_id] = values or {}
            if shared:
                shared_bindings[skill_id] = selected_ids
        owners = {skill_id: actor.tenant_id for skill_id in mounts}
        owners.update(dict.fromkeys(published, ASSET_OWNER_TENANT_ID))
        if not owners:
            return {}
        catalog = {skill.skill_id: skill for skill in session.scalars(select(SkillInfo).where(
            tuple_(SkillInfo.skill_id, SkillInfo.tenant_id).in_(list(owners.items())), SkillInfo.delete_flag != "Y",
        ))}
        if catalog.keys() != owners.keys():
            return None

        tenant_mount_ids = mounts.keys() - published.keys()
        if tenant_mount_ids:
            groups = set(query_group_ids_by_user_in_tenant(
                actor.user_id, actor.tenant_id, session_factory=lambda: nullcontext(session),
            ))
            role = get_user_role_by_tenant(actor.user_id, actor.tenant_id, session_factory=lambda: nullcontext(session))
            for skill_id in tenant_mount_ids:
                skill = catalog[skill_id]
                if not can_view_skill(
                    skill={"source": skill.source, "created_by": skill.created_by, "group_ids": skill.group_ids,
                           "ingroup_permission": skill.ingroup_permission},
                    user_id=actor.user_id, user_role=role, user_group_ids=groups,
                ):
                    return None

        names = {skill_id: catalog[skill_id].skill_name for skill_id in dict.fromkeys([*published, *mounts])}
        packages = {
            i: (skill.official_package.get("name") if isinstance(getattr(skill, "official_package", None), dict)
                else None)
            for i, skill in catalog.items() if skill.source == "official"
        }
        selected = select_workbench_skill_ids(names, mounts, packages)
        if expected_ids is not None and expected_ids != set(selected):
            return None
        dependencies = {skill_id: [] for skill_id in selected}
        for skill_id, tool_id in session.execute(select(SkillToolRelation.skill_id, SkillToolRelation.tool_id).where(
            SkillToolRelation.skill_id.in_(selected), SkillToolRelation.delete_flag != "Y",
        )):
            dependencies[skill_id].append(tool_id)
        rows = {}
        policy = None
        for skill_id in selected:
            skill = catalog[skill_id]
            package = getattr(skill, "official_package", None)
            tool_ids = sorted(dependencies[skill_id])
            if isinstance(package, dict) and package.get("name") == OFFICIAL_EMAIL_PACKAGE:
                if skill.source != "official":
                    raise WorkbenchError("RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE")
                definitions = [
                    {"name": tool.name, "tool_id": tool_id} for tool_id in tool_ids
                    if (tool := session.get(ToolInfo, tool_id)) is not None and tool.author == owners[skill_id]
                    and tool.delete_flag != "Y" and tool.source == "local" and tool.is_available is True
                ]
                shared = workbench_email_mount(
                    definitions, mounts.get(skill_id), shared_bindings.get(skill_id), skill_id in shared_bindings,
                )
                tool_ids = sorted(int(key) for key in shared["operations"])
            else:
                shared = workbench_shared_tool(
                    trusted_official_skill(skill.source, package), tool_ids, mounts.get(skill_id),
                    skill_id in shared_bindings,
                )
            if shared:
                if policy is None:
                    policy = load_tool_denylist(actor.tenant_id, session=session)
                for tool_id in tool_ids:
                    definition = session.get(ToolInfo, tool_id)
                    if (definition is None or definition.author != owners[skill_id] or definition.delete_flag == "Y"
                            or definition.source != "local" or definition.is_available is not True
                            or policy.blocks_skill(names[skill_id], skill_id)
                            or policy.blocks(definition.name, tool_id)):
                        raise WorkbenchError("RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE")
            rows[skill_id] = {
                "skill_id": skill_id, "name": names[skill_id], "description": skill.skill_description or "",
                "owner_tenant_id": owners[skill_id],
                "config": {} if shared else resolve_skill_config(
                    skill.config_schemas or [], skill.config_values or {},
                    published.get(skill_id, {}), mounts.get(skill_id, {}),
                ),
                "tool_ids": tool_ids,
                **({"shared_tool": shared} if shared else {}),
            }
        return rows


def read_workbench_derived_tools(
    agent_id: int, version_no: int, tenant_id: str, skills: list[dict],
) -> list[dict]:
    """Rebuild tools for verified root Skills using the pinned base for shared mounts."""
    contributions = {}
    for skill in skills:
        for tool_id in skill["tool_ids"]:
            contributions.setdefault(tool_id, []).append(skill)
    if not contributions:
        return []

    tool, instance = ToolInfo, ToolInstance
    shared_ids = {tool_id for tool_id, group in contributions.items() if any(skill.get("shared_tool") for skill in group)}
    explicit_scope = (
        instance.tool_id == tool.tool_id, instance.agent_id == agent_id, instance.version_no == version_no,
        instance.tenant_id.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
        instance.enabled.is_(True), instance.delete_flag != "Y",
    )
    explicit = select(instance.tool_instance_id).where(
        *explicit_scope, instance.tenant_id == tenant_id,
    ).correlate(tool).exists()
    statement = select(
        tool.tool_id, tool.name, tool.class_name, tool.source, tool.usage, tool.origin_name, tool.params,
        tool.description, tool.inputs, tool.output_type, tool.is_available,
    )
    if shared_ids:
        statement = statement.add_columns(
            instance.tool_instance_id, instance.params.label("mount_base_params"),
        ).outerjoin(instance, and_(*explicit_scope)).where(or_(
            and_(tool.tool_id.in_(shared_ids), tool.author.in_((tenant_id, ASSET_OWNER_TENANT_ID))),
            and_(tool.author == tenant_id, ~explicit),
        ))
    else:
        statement = statement.where(tool.author == tenant_id, ~explicit)
    with get_db_session() as session:
        rows = session.execute(statement.where(
            tool.tool_id.in_(contributions), tool.delete_flag != "Y",
            tool.is_available.is_(True), tool.source.in_(("local", "mcp", "langchain")),
        ).order_by(tool.tool_id)).mappings().all()

    tools = []
    active_shared = set()
    for row in rows:
        tool_id = row["tool_id"]
        contributors = contributions[tool_id]
        if tool_id in shared_ids:
            if tool_id in active_shared:
                raise ValidationError("Ambiguous shared Tool binding")
            active_shared.add(tool_id)
            shared = [skill for skill in contributors if skill.get("shared_tool")]
            base = (row["mount_base_params"] or {}) if row.get("tool_instance_id") is not None else None
            values, _ = workbench_tool_params(row, base, shared)
            tools.append({
                **{key: value for key, value in row.items() if key != "mount_base_params"},
                "instance_params": values, "shared_tool_mount": True,
                "workbench_skill_ids": sorted({skill["skill_id"] for skill in shared}),
            })
            continue
        params = row["params"] or []
        declared = {param["name"] for param in params}
        values = merge_skill_tool_parameters(tool_id, [
            (skill["name"], {name: value for name, value in skill["config"].items() if name in declared})
            for skill in contributors
        ])
        tools.append({
            **row, "instance_params": {}, "workbench_skill_ids": sorted({skill["skill_id"] for skill in contributors}),
            "params": [{**param, "default": values[param["name"]]} if param["name"] in values else param
                       for param in params],
        })
    if active_shared != shared_ids:
        raise ValidationError("Official Workbench Skill Tool definition is missing")
    return tools
