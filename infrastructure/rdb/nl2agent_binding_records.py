# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read the exact draft bindings and their authorized tenant catalog records."""

from contextlib import nullcontext

from sqlalchemy import select

from infrastructure.mcp_visibility import filter_visible_mcp_records
from infrastructure.rdb.account_access import (
    get_user_role_by_tenant,
    query_group_ids_by_user_in_tenant,
)
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.mcp_execution_records import McpRecord, ToolInfo, ToolInstance
from infrastructure.rdb.nl2agent_drafts import _owned_editable_draft
from infrastructure.rdb.orm import as_dict
from infrastructure.rdb.skill_execution_records import SkillInfo, SkillInstance
from infrastructure.resource_denylist import load_tool_denylist
from infrastructure.workbench_skill_execution import can_view_skill


def _instances(session, model, agent_id, tenant_id) -> list[dict]:
    return [as_dict(row) for row in session.scalars(select(model).where(
        model.agent_id == agent_id, model.tenant_id == tenant_id, model.version_no == 0,
        model.enabled.is_(True), model.delete_flag != "Y",
    ))]


def _tool_catalog(session, tools, tenant_id):
    if not tools:
        return []
    return [as_dict(row) for row in session.scalars(select(ToolInfo).where(
        ToolInfo.tool_id.in_({row["tool_id"] for row in tools}),
        ToolInfo.author == tenant_id, ToolInfo.delete_flag != "Y",
    ))]


def _visible_mcp(session, catalog, tenant_id, user_id, groups):
    names = {row["usage"] for row in catalog if row["source"] == "mcp" and row["is_available"] is True}
    if not names:
        return set()
    servers = session.execute(select(
        McpRecord.mcp_name, McpRecord.group_ids, McpRecord.ingroup_permission, McpRecord.created_by, McpRecord.user_id,
    ).where(
        McpRecord.tenant_id == tenant_id, McpRecord.delete_flag != "Y", McpRecord.enabled.is_(True),
        McpRecord.mcp_name.in_(names),
    )).mappings()
    return {
        row["mcp_name"]
        for row in filter_visible_mcp_records([dict(row) for row in servers], user_id, [str(group) for group in groups])
    }


def _skill_catalog(session, skills, tenant_id, user_id, role, groups):
    if not skills:
        return []
    catalog = []
    for row in session.scalars(select(SkillInfo).where(
        SkillInfo.skill_id.in_({skill["skill_id"] for skill in skills}),
        SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag != "Y",
    )):
        skill = as_dict(row)
        if can_view_skill(skill=skill, user_id=user_id, user_role=role, user_group_ids=groups):
            catalog.append({
                **skill, "name": row.skill_name, "description": row.skill_description,
                "tags": row.skill_tags, "content": row.skill_content or "",
            })
    return catalog


def read_creator_binding_records(agent_id: int, tenant_id: str, user_id: str) -> dict:
    with get_db_session() as session:
        draft = as_dict(_owned_editable_draft(session, agent_id, tenant_id, user_id))
        tools = _instances(session, ToolInstance, agent_id, tenant_id)
        skills = _instances(session, SkillInstance, agent_id, tenant_id)
        tool_catalog = _tool_catalog(session, tools, tenant_id)
        role = get_user_role_by_tenant(user_id, tenant_id, session_factory=lambda: nullcontext(session))
        groups = set(query_group_ids_by_user_in_tenant(user_id, tenant_id, session_factory=lambda: nullcontext(session)))
        skill_catalog = _skill_catalog(session, skills, tenant_id, user_id, role, groups)
        return {
            "draft": draft, "tools": tools, "skills": skills, "tool_catalog": tool_catalog,
            "skill_catalog": skill_catalog,
            "mcp_names": _visible_mcp(session, tool_catalog, tenant_id, user_id, groups),
            "policy": load_tool_denylist(tenant_id, session=session) if tool_catalog or skill_catalog else None,
        }
