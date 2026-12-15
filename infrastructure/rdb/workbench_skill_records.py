# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read tenant Skill and tool catalog records for verified Workbench mounts."""

from contextlib import nullcontext

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from sqlalchemy import select, text, tuple_
from sqlalchemy.orm import aliased

from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.knowledge_tool_parameters import knowledge_tool_name, storage_knowledge_params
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
from infrastructure.skill_execution import merge_skill_tool_parameters
from infrastructure.workbench_skill_execution import (
    can_view_skill,
    resolve_skill_config,
    select_workbench_skill_ids,
)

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
        published = {}
        for skill_id, values in session.execute(select(SkillInstance.skill_id, SkillInstance.config_values).where(
            SkillInstance.agent_id == agent_id, SkillInstance.version_no == agent_version,
            SkillInstance.tenant_id == ASSET_OWNER_TENANT_ID, SkillInstance.enabled.is_(True),
            SkillInstance.delete_flag != "Y",
        )):
            if skill_id in published:
                return None
            published[skill_id] = values or {}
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
        selected = select_workbench_skill_ids(names, mounts)
        if expected_ids is not None and expected_ids != set(selected):
            return None
        dependencies = {skill_id: [] for skill_id in selected}
        for skill_id, tool_id in session.execute(select(SkillToolRelation.skill_id, SkillToolRelation.tool_id).where(
            SkillToolRelation.skill_id.in_(selected), SkillToolRelation.delete_flag != "Y",
        )):
            dependencies[skill_id].append(tool_id)
        rows = {}
        for skill_id in selected:
            skill = catalog[skill_id]
            rows[skill_id] = {
                "skill_id": skill_id, "name": names[skill_id], "description": skill.skill_description or "",
                "owner_tenant_id": owners[skill_id],
                "config": resolve_skill_config(
                    skill.config_schemas or [], skill.config_values or {},
                    published.get(skill_id, {}), mounts.get(skill_id, {}),
                    skill_name=names[skill_id] if skill.source == "official" else None,
                ),
                "tool_ids": sorted(dependencies[skill_id]),
            }
        return rows


def read_workbench_derived_tools(
    agent_id: int, version_no: int, tenant_id: str, skills: list[dict],
) -> list[dict]:
    """Rebuild tool rows contributed by verified root skills without overriding Agent instances."""
    contributions = {}
    for skill in skills:
        for tool_id in skill["tool_ids"]:
            contributions.setdefault(tool_id, []).append(skill)
    if not contributions:
        return []

    tool, instance = ToolInfo, ToolInstance
    explicit = select(instance.tool_instance_id).where(
        instance.tool_id == tool.tool_id, instance.agent_id == agent_id, instance.version_no == version_no,
        instance.tenant_id == tenant_id, instance.enabled.is_(True), instance.delete_flag != "Y",
    ).exists()
    with get_db_session() as session:
        rows = session.execute(select(
            tool.tool_id, tool.name, tool.class_name, tool.source, tool.usage, tool.origin_name, tool.params,
            tool.description, tool.inputs, tool.output_type,
        ).where(
            tool.tool_id.in_(contributions), tool.author == tenant_id, tool.delete_flag != "Y",
            tool.is_available.is_(True), tool.source.in_(("local", "mcp", "langchain")), ~explicit,
        ).order_by(tool.tool_id)).mappings().all()

    tools = []
    for row in rows:
        tool_id = row["tool_id"]
        contributors = contributions[tool_id]
        params = row["params"] or []
        declared = {param["name"] for param in params}
        name = knowledge_tool_name(row["name"], row["class_name"]) if row["source"] == "local" else None
        values = merge_skill_tool_parameters(tool_id, [
            (skill["name"], {key: value for key, value in storage_knowledge_params(name, skill["config"]).items()
                             if key in declared})
            for skill in contributors
        ])
        tools.append({
            **row, "instance_params": {}, "workbench_skill_ids": sorted({skill["skill_id"] for skill in contributors}),
            "params": [{**param, "default": values[param["name"]]} if param["name"] in values else param
                       for param in params],
        })
    return tools
