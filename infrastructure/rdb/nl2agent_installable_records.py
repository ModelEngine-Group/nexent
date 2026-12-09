# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read the tenant's installable Creator catalog without loading package payloads."""

from contextlib import nullcontext

from contracts.constants.constants import CAN_EDIT_ALL_USER_ROLES
from contracts.roles import has_any_role

from infrastructure.mcp_visibility import filter_visible_mcp_records
from sqlalchemy import and_, func, or_, select

from infrastructure.rdb.account_access import (
    get_user_role_by_tenant,
    query_group_ids_by_user_in_tenant,
)
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.mcp_execution_records import McpMarketRecord, McpRecord
from infrastructure.rdb.nl2agent_drafts import _owned_editable_draft
from infrastructure.rdb.skill_execution_records import SkillInfo, SkillRepository
from infrastructure.resource_denylist import load_tool_denylist
from infrastructure.official_skill_packages import OFFICIAL_SINGLE_TOOL_PACKAGES


def mcp_market_visibility(user_id: str, group_ids: list[int]):
    record = McpMarketRecord
    group_values = [str(group) for group in group_ids]
    conditions = [record.user_id == user_id, record.group_ids.is_(None), record.group_ids == ""]
    if group_values:
        conditions.append(func.string_to_array(record.group_ids, ",").bool_op("&&")(group_values))
    return or_(*conditions)


def _official_skills(session, tenant_id, archive_names):
    if not archive_names:
        return []
    package_name = SkillInfo.official_package["name"].astext
    rows = session.execute(select(
        SkillInfo.skill_name, SkillInfo.tenant_id, SkillInfo.skill_description, package_name,
    ).where(
        or_(SkillInfo.skill_name.in_(archive_names), package_name.in_(archive_names)), SkillInfo.delete_flag != "Y",
        or_(SkillInfo.tenant_id == tenant_id, SkillInfo.tenant_id.is_(None)),
    ))
    installed = set()
    descriptions = {}
    for name, owner, description, official_name in rows:
        if owner == tenant_id:
            if official_name in OFFICIAL_SINGLE_TOOL_PACKAGES:
                installed.add(official_name)
            elif name not in OFFICIAL_SINGLE_TOOL_PACKAGES:
                installed.add(name)
        else:
            descriptions[name] = description
    return [
        {"name": name, "description": descriptions.get(name), "status": "installable"}
        for name in archive_names if name not in installed
    ]


def _repository_skills(session, tenant_id):
    skill = SkillRepository
    statement = select(skill.skill_repository_id, skill.name, skill.description, skill.tags, skill.content).where(
        skill.publisher_tenant_id == tenant_id, skill.status == "shared", skill.delete_flag != "Y",
    ).order_by(skill.skill_repository_id.desc())
    return [dict(row) for row in session.execute(statement).mappings()]


def _repository_mcps(session, tenant_id, user_id):
    def same_session():
        return nullcontext(session)

    market = McpMarketRecord
    source = McpRecord
    statement = select(
        market.market_id.label("marketId"), market.mcp_name.label("name"),
        market.description, market.content, market.tags,
        market.mcp_server.label("serverUrl"), market.transport_type.label("transportType"),
        market.config_json.label("configJson"), market.registry_json.label("registryJson"),
        source.container_port.label("containerPort"),
    ).outerjoin(source, and_(
        source.mcp_id == market.source_mcp_id, source.tenant_id == market.tenant_id, source.delete_flag != "Y",
    )).where(
        market.tenant_id == tenant_id, market.review_status == "shared", market.delete_flag != "Y",
    ).order_by(market.market_id.desc())
    role = get_user_role_by_tenant(user_id, tenant_id, session_factory=same_session)
    if not has_any_role(role, CAN_EDIT_ALL_USER_ROLES):
        groups = query_group_ids_by_user_in_tenant(user_id, tenant_id, session_factory=same_session)
        statement = statement.where(mcp_market_visibility(user_id, groups))
    return [dict(row) for row in session.execute(statement).mappings()]


def read_creator_installable_records(agent_id: int, tenant_id: str, user_id: str, archive_names: list[str]):
    with get_db_session() as session:
        _owned_editable_draft(session, agent_id, tenant_id, user_id)
        return (
            _official_skills(session, tenant_id, archive_names),
            _repository_skills(session, tenant_id),
            _repository_mcps(session, tenant_id, user_id),
            load_tool_denylist(tenant_id, session=session),
        )


def read_visible_creator_repository_mcps(agent_id: int, tenant_id: str, user_id: str, market_ids: set[int]):
    with get_db_session() as session:
        _owned_editable_draft(session, agent_id, tenant_id, user_id)
        groups = query_group_ids_by_user_in_tenant(user_id, tenant_id, session_factory=lambda: nullcontext(session))
        mcp = McpRecord
        rows = session.execute(select(
            mcp.market_id, mcp.mcp_name, mcp.enabled, mcp.created_by, mcp.user_id, mcp.group_ids, mcp.ingroup_permission,
        ).where(
            mcp.market_id.in_(market_ids), mcp.tenant_id == tenant_id, mcp.delete_flag != "Y",
        )).mappings()
        return filter_visible_mcp_records([dict(row) for row in rows], user_id, [str(group) for group in groups])


def read_creator_repository_mcp_states(agent_id: int, tenant_id: str, user_id: str, market_ids: set[int]):
    statuses = {}
    for record in read_visible_creator_repository_mcps(agent_id, tenant_id, user_id, market_ids):
        ref = f"tenant_mcp_repository:{record['market_id']}"
        if record.get("enabled"):
            statuses[ref] = "installed"
        else:
            statuses.setdefault(ref, "disabled")
    return statuses
