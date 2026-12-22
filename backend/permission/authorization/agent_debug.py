# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorization shared by native Agent debug entrypoints."""

from contracts.constants.constants import (
    ASSET_OWNER_ROLE,
    ASSET_OWNER_TENANT_ID,
    PERMISSION_EDIT,
    PERMISSION_PRIVATE,
    PERMISSION_READ,
)
from contracts.errors.exceptions import AgentNotFoundError, ForbiddenError
from contracts.access.roles import has_any_role
from permission.authorization.rbac import has_permission
from permission.authorization.roles import is_asset_owner

from infrastructure.rdb.account_access import (
    get_user_role_by_tenant,
    query_group_ids_by_user_in_tenant,
)
from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id
from permission.authorization.workbench_skills import _to_group_id_set


def resolve_agent_list_permission(user_role, agent: dict, user_id: str, can_edit_all: bool) -> str:
    """Keep platform-owned drafts read-only for users without the Asset Owner role."""
    if agent.get("tenant_id") == ASSET_OWNER_TENANT_ID and not is_asset_owner(user_role):
        return PERMISSION_READ
    if can_edit_all or str(agent.get("created_by")) == str(user_id):
        return PERMISSION_EDIT
    permission = agent.get("ingroup_permission")
    return permission if permission is not None else PERMISSION_READ


def has_agent_group_access(agent: dict, user_id: str, tenant_id: str) -> bool:
    """Check whether the Agent is shared with one of the user's active groups."""
    if agent.get("ingroup_permission") == PERMISSION_PRIVATE:
        return False
    groups = query_group_ids_by_user_in_tenant(user_id, tenant_id)
    return bool(_to_group_id_set(agent.get("group_ids")).intersection(groups))


def authorize_debug_version(agent_id: int, version_no: int, user_id: str, tenant_id: str) -> dict:
    agent = search_agent_info_by_agent_id(agent_id, tenant_id, version_no)
    if agent.get("tenant_id") != tenant_id:
        raise AgentNotFoundError("agent not found")
    role = get_user_role_by_tenant(user_id=user_id, tenant_id=tenant_id)
    can_edit_all = has_permission(role, "agent:full_scope", tenant_id=tenant_id)
    if not can_edit_all and str(agent.get("created_by")) != user_id:
        if not has_agent_group_access(agent, user_id, tenant_id):
            raise ForbiddenError("Agent is not accessible to the current identity")
    if version_no == 0 and resolve_agent_list_permission(role, agent, user_id, can_edit_all) != PERMISSION_EDIT:
        raise ForbiddenError("You do not have permission to debug this draft")
    return agent
