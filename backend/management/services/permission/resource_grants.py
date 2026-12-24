# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Grant list view shared by the resource types served by ``GET /api/grant/list``."""

import logging

from sqlalchemy import select

from ext_components.aidp.services import aidp_permission_service
from contracts.errors.exceptions import AgentNotFoundError, McpNotFoundError, SkillException
from permission.authorization.agent_debug import resolve_agent_list_permission
from infrastructure.rdb.account_access import get_user_role_by_tenant
from infrastructure.rdb.account_record import TenantGroupInfo
from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.model_records import get_model_by_model_id
from management.db.skill.repository import get_skill_by_id
from management.services.mcp.access import load_visible_mcp_record
from management.utils.group_tree import path_ids
from management.services.skill.permission import _can_manage_skill_access, skill_access
from permission.authorization import grant_storage
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope, ResourceType

logger = logging.getLogger(__name__)


def build_grant_list(
    resource_type, resource_id, tenant_id, records: list[GrantRecord], *, page=None, page_size=None,
):
    """Return the grant list of one resource with the display name and path of every group."""
    group_ids = [grant.group_id for grant in records if grant.group_id is not None]

    groups = {}
    group_names = {}
    if group_ids:
        with get_db_session() as session:
            active_groups = select(TenantGroupInfo.group_id, TenantGroupInfo.group_name).where(
                TenantGroupInfo.tenant_id == tenant_id, TenantGroupInfo.delete_flag == "N",
            )
            groups = {
                group_id: (name, path_ids(path))
                for group_id, name, path in session.execute(
                    active_groups.add_columns(TenantGroupInfo.group_path).where(TenantGroupInfo.group_id.in_(group_ids))
                )
            }
            group_names = {group_id: name for group_id, (name, _) in groups.items()}
            ancestor_ids = {node for _, path in groups.values() for node in path} - group_names.keys()
            if ancestor_ids:
                group_names.update(
                    (group_id, name) for group_id, name in session.execute(
                        active_groups.where(TenantGroupInfo.group_id.in_(ancestor_ids))
                    )
                )
    items = [
        {
            "group_id": grant.group_id,
            "group_name": groups[grant.group_id][0],
            "group_path": " / ".join(group_names[node] for node in groups[grant.group_id][1] if node in group_names)
            or groups[grant.group_id][0],
            "action": grant.action,
        }
        for grant in records if grant.group_id in groups
    ]
    # A tenant-wide grant has no group rows; report its scope and action instead.
    everyone = next((grant for grant in records if grant.scope == GrantScope.ALL), None)
    result = {
        "resource_type": resource_type, "resource_id": resource_id,
        "scope": "all" if everyone is not None else "groups", "total": len(items),
        "items": items,
    }
    if resource_type != ResourceType.MODEL:
        result["total_edit"] = sum(item["action"] == GrantAction.EDIT for item in items)
        result["total_view"] = sum(item["action"] == GrantAction.VIEW for item in items)
    if everyone is not None:
        result["action"] = everyone.action
    if page is not None and page_size is not None:
        start = (page - 1) * page_size
        result.update(page=page, page_size=page_size, total_pages=(len(items) + page_size - 1) // page_size)
        result["items"] = items[start:start + page_size]
    return result


def list_model_grants(model_id, _user_id, tenant_id, *, page=None, page_size=None):
    identifier = int(model_id)
    if not 0 < identifier < 2**31 or get_model_by_model_id(identifier, tenant_id) is None:
        raise ValueError("Model not found")
    with get_db_session() as session:
        records = grant_storage.list_for_resource(
            session, tenant_id=tenant_id, resource_type=ResourceType.MODEL, resource_id=str(identifier),
        )
    return build_grant_list(ResourceType.MODEL, str(identifier), tenant_id, records, page=page, page_size=page_size)


def list_aidp_knowledge_grants(kb_id, user_id, tenant_id, *, page=None, page_size=None):
    """Return the grants of one AIDP knowledge base to a caller who can read it.

    Raises the AIDP not-found and permission-denied errors, so the endpoint
    answers 404 and 403 exactly as the AIDP management routes do.
    """
    aidp_permission_service.require_permission(kb_id, user_id, tenant_id, aidp_permission_service.REQUIRE_READ)
    with get_db_session() as session:
        records = grant_storage.list_for_resource(
            session, tenant_id=tenant_id, resource_type=ResourceType.AIDP_KB, resource_id=kb_id,
        )
    return build_grant_list(ResourceType.AIDP_KB, kb_id, tenant_id, records, page=page, page_size=page_size)


def list_agent_grants(agent_id, user_id, tenant_id, *, page=None, page_size=None):
    """Return the grants of one Agent to a caller who can read it.

    Raises ``AgentNotFoundError`` for an unknown Agent and ``PermissionError``
    for an Agent the caller may not read.
    """
    try:
        agent = search_agent_info_by_agent_id(int(agent_id), tenant_id, 0)
    except ValueError as exc:
        raise AgentNotFoundError("agent not found") from exc
    role = get_user_role_by_tenant(user_id=user_id, tenant_id=tenant_id)
    # The same answer as the detail route: a reader of the Agent reads its grants.
    if resolve_agent_list_permission(role, agent, user_id) is None:
        raise PermissionError("No permission to access this agent")
    owner_tenant = agent.get("tenant_id") or tenant_id
    with get_db_session() as session:
        records = grant_storage.list_for_resource(
            session, tenant_id=owner_tenant, resource_type=ResourceType.AGENT, resource_id=str(agent["agent_id"]),
        )
    return build_grant_list(
        ResourceType.AGENT, str(agent["agent_id"]), owner_tenant, records, page=page, page_size=page_size,
    )


def list_mcp_grants(mcp_id, user_id, tenant_id, *, page=None, page_size=None):
    """Return the grants of one MCP service to a caller who can see it.

    Raises ``McpNotFoundError`` for an unknown service and for one the caller
    holds no grant for, as the MCP management routes do. The service id is
    normalised once, so a padded identifier reads the grants of its record.
    """
    try:
        service_id = int(mcp_id)
    except ValueError as exc:
        raise McpNotFoundError("MCP record not found") from exc
    resource_id = str(service_id)
    load_visible_mcp_record(service_id, tenant_id, user_id)
    with get_db_session() as session:
        records = grant_storage.list_for_resource(
            session, tenant_id=tenant_id, resource_type=ResourceType.MCP, resource_id=resource_id,
        )
    return build_grant_list(ResourceType.MCP, resource_id, tenant_id, records, page=page, page_size=page_size)


def list_skill_grants(skill_id, user_id, tenant_id, *, page=None, page_size=None):
    """Return the grants of one skill to a caller who can see it.

    Raises ``SkillException`` for an unknown skill and for one the caller
    holds no grant for, because the skill detail route answers both as not
    found. The skill id is normalised once, so a padded identifier reads the
    grants of its row.
    """
    try:
        resource_id = int(skill_id)
    except ValueError as exc:
        raise SkillException(f"Skill not found: {skill_id}") from exc
    skill = get_skill_by_id(resource_id, tenant_id)
    # The same answer as the detail route: a reader of the skill reads its grants.
    access = skill_access(skill, user_id, tenant_id) if skill is not None else None
    if access is None:
        raise SkillException(f"Skill not found: {skill_id}")
    with get_db_session() as session:
        records = grant_storage.list_for_resource(
            session, tenant_id=tenant_id, resource_type=ResourceType.SKILL, resource_id=str(resource_id),
        )
    result = build_grant_list(
        ResourceType.SKILL, str(resource_id), tenant_id, records, page=page, page_size=page_size,
    )
    result["can_manage_grants"] = access == GrantAction.EDIT and _can_manage_skill_access(skill, user_id, tenant_id)
    return result
