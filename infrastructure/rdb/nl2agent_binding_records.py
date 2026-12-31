# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read authorized tenant catalog records for Creator search and draft bindings."""

from contextlib import nullcontext

from sqlalchemy import select

from infrastructure.mcp_access import resolve_mcp_grants
from infrastructure.rdb.account_access import get_user_role_by_tenant
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.mcp_execution_records import McpRecord, ToolInfo, ToolInstance
from infrastructure.rdb.nl2agent_drafts import _owned_editable_draft
from infrastructure.rdb.orm import as_dict
from infrastructure.rdb.skill_execution_records import SkillInfo, SkillInstance, SkillToolRelation
from infrastructure.official_skill_packages import is_official_tool_skill
from permission.authorization.tool_access import load_tool_denylist
from infrastructure.skill_access import resolve_skill_grants


def _instances(session, model, agent_id, tenant_id) -> list[dict]:
    return [as_dict(row) for row in session.scalars(select(model).where(
        model.agent_id == agent_id, model.tenant_id == tenant_id, model.version_no == 0,
        model.enabled.is_(True), model.delete_flag != "Y",
    ))]


def _tool_catalog(session, tenant_id, *, tool_ids=None):
    statement = select(ToolInfo).where(ToolInfo.author == tenant_id, ToolInfo.delete_flag != "Y")
    if tool_ids is not None:
        if not tool_ids:
            return []
        statement = statement.where(ToolInfo.tool_id.in_(tool_ids))
    return [as_dict(row) for row in session.scalars(statement)]


def _visible_mcp(session, catalog, tenant_id, user_id, role):
    """Return the names of the used MCP services the caller holds a grant for."""
    names = {row["usage"] for row in catalog if row["source"] == "mcp" and row["is_available"] is True}
    if not names:
        return set()
    servers = [dict(row) for row in session.execute(select(
        McpRecord.mcp_id, McpRecord.mcp_name, McpRecord.created_by, McpRecord.user_id,
    ).where(
        McpRecord.tenant_id == tenant_id, McpRecord.delete_flag != "Y", McpRecord.enabled.is_(True),
        McpRecord.mcp_name.in_(names),
    )).mappings()]
    grants = resolve_mcp_grants(servers, tenant_id=tenant_id, user_id=user_id, user_role=role, session=session)
    return {row["mcp_name"] for row in servers if grants.get(row["mcp_id"]) is not None}


def _skill_catalog(session, tenant_id, user_id, role, *, skill_ids=None):
    statement = select(SkillInfo).where(SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag != "Y")
    if skill_ids is not None:
        if not skill_ids:
            return []
        statement = statement.where(SkillInfo.skill_id.in_(skill_ids))
    rows = [(row, as_dict(row)) for row in session.scalars(statement)]
    # Access comes from the unified grant table; the group columns grant nothing.
    grants = resolve_skill_grants(
        [skill for _, skill in rows], user_id=user_id, user_role=role, session=session
    )
    catalog = []
    for row, skill in rows:
        if skill.get("skill_id") not in grants:
            continue
        tags = [row.skill_tags] if isinstance(row.skill_tags, str) else row.skill_tags or []
        normalized_tags = (
            [tag.strip() for tag in tags if isinstance(tag, str) and tag.strip()]
            if isinstance(tags, list) else []
        )
        catalog.append({
            **skill, "name": row.skill_name, "description": row.skill_description,
            "tags": normalized_tags,
            "content": row.skill_content or "",
        })
    trusted = {
        skill["skill_id"]: skill for skill in catalog
        if is_official_tool_skill(skill.get("source"), skill.get("name"))
    }
    if trusted:
        for skill_id, tool_id in session.execute(select(SkillToolRelation.skill_id, SkillToolRelation.tool_id).where(
            SkillToolRelation.skill_id.in_(trusted), SkillToolRelation.delete_flag == "N",
        )):
            trusted[skill_id].setdefault("tool_ids", []).append(tool_id)
    return catalog


def _catalog_records(session, tenant_id, user_id, *, tool_ids=None, skill_ids=None):
    role = get_user_role_by_tenant(user_id, tenant_id, session_factory=lambda: nullcontext(session))
    tools = _tool_catalog(session, tenant_id, tool_ids=tool_ids)
    skills = _skill_catalog(session, tenant_id, user_id, role, skill_ids=skill_ids)
    return {
        "tool_catalog": tools,
        "skill_catalog": skills,
        "mcp_names": _visible_mcp(session, tools, tenant_id, user_id, role),
        "policy": load_tool_denylist(tenant_id, session=session) if tools or skills else None,
    }


def read_creator_catalog_records(agent_id: int, tenant_id: str, user_id: str) -> dict:
    with get_db_session() as session:
        _owned_editable_draft(session, agent_id, tenant_id, user_id)
        return _catalog_records(session, tenant_id, user_id)


def read_creator_binding_records(
    agent_id: int, tenant_id: str, user_id: str, *, include_unbound: bool = False,
) -> dict:
    with get_db_session() as session:
        draft = as_dict(_owned_editable_draft(session, agent_id, tenant_id, user_id))
        tools = _instances(session, ToolInstance, agent_id, tenant_id)
        skills = _instances(session, SkillInstance, agent_id, tenant_id)
        catalog = _catalog_records(
            session, tenant_id, user_id,
            tool_ids=None if include_unbound else {row["tool_id"] for row in tools},
            skill_ids=None if include_unbound else {row["skill_id"] for row in skills},
        )
        return {"draft": draft, "tools": tools, "skills": skills, **catalog}
