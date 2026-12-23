# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorization shared by native Agent debug entrypoints."""

from contracts.constants.constants import (
    ASSET_OWNER_ROLE,
    ASSET_OWNER_TENANT_ID,
    CAN_EDIT_ALL_USER_ROLES,
    PERMISSION_EDIT,
    PERMISSION_PRIVATE,
    PERMISSION_READ,
)
from contracts.errors.exceptions import AgentNotFoundError, ForbiddenError
from contracts.access.roles import has_any_role
from permission.authorization.rbac import has_permission
from permission.authorization.roles import is_asset_owner, is_tenant_admin

from infrastructure.rdb.account_access import (
    get_user_role_by_tenant,
    query_group_ids_by_user_in_tenant,
)
from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id
from permission.authorization.workbench_skills import _to_group_id_set


def resolve_agent_list_permission(
    user_role, agent: dict, user_id: str, can_edit_all: bool, *, private_bypass: bool = False
) -> str:
    """Keep platform-owned drafts read-only for users without the Asset Owner role.

    ``can_edit_all`` carries the whole-catalog reach (agent:full_scope or the
    built-in whole-catalog roles). A PRIVATE agent stays editable for its
    creator and for identities with ``private_bypass`` (the built-in tenant
    administrators); a custom full-scope role only widens the group range and
    never gains edit on another user's private record, so the badge agrees
    with the list visibility and the draft-edit gate.
    """
    if agent.get("tenant_id") == ASSET_OWNER_TENANT_ID and not is_asset_owner(user_role):
        return PERMISSION_READ
    if str(agent.get("created_by")) == str(user_id):
        return PERMISSION_EDIT
    if agent.get("ingroup_permission") == PERMISSION_PRIVATE and not private_bypass:
        return PERMISSION_PRIVATE
    if can_edit_all:
        return PERMISSION_EDIT
    permission = agent.get("ingroup_permission")
    return permission if permission is not None else PERMISSION_READ


def has_agent_group_access(agent: dict, user_id: str, tenant_id: str) -> bool:
    """Check whether the Agent is shared with one of the user's active groups."""
    if agent.get("ingroup_permission") == PERMISSION_PRIVATE:
        return False
    groups = query_group_ids_by_user_in_tenant(user_id, tenant_id)
    return bool(_to_group_id_set(agent.get("group_ids")).intersection(groups))


def agent_visible_to_user(
    agent: dict,
    user_id: str,
    user_group_ids: set,
    *,
    widen_group_scope: bool,
    private_bypass: bool = False,
) -> bool:
    """One visibility rule for list, detail, debug and workbench entrypoints.

    ``widen_group_scope`` (agent:full_scope, or the built-in whole-catalog
    roles) widens the group range to the whole tenant. Another user's PRIVATE
    agent stays hidden unless ``private_bypass`` is set, which only the
    built-in tenant administrators (ADMIN/SU) receive: they keep the legacy
    whole-catalog reach, while custom full-scope roles never see private
    records they did not create.
    """
    if str(agent.get("created_by")) == str(user_id):
        return True
    if agent.get("ingroup_permission") == PERMISSION_PRIVATE and not private_bypass:
        return False
    if widen_group_scope:
        return True
    return bool(user_group_ids.intersection(_to_group_id_set(agent.get("group_ids"))))


def authorize_debug_version(agent_id: int, version_no: int, user_id: str, tenant_id: str) -> dict:
    agent = search_agent_info_by_agent_id(agent_id, tenant_id, version_no)
    if agent.get("tenant_id") != tenant_id:
        raise AgentNotFoundError("agent not found")
    role = get_user_role_by_tenant(user_id=user_id, tenant_id=tenant_id)
    whole_catalog = has_permission(role, "agent:full_scope", tenant_id=tenant_id) or has_any_role(
        role, CAN_EDIT_ALL_USER_ROLES
    )
    if not agent_visible_to_user(
        agent,
        user_id,
        set(query_group_ids_by_user_in_tenant(user_id, tenant_id)),
        widen_group_scope=whole_catalog,
        private_bypass=is_tenant_admin(role),
    ):
        raise ForbiddenError("Agent is not accessible to the current identity")
    if version_no == 0 and resolve_agent_list_permission(
        role, agent, user_id, whole_catalog, private_bypass=is_tenant_admin(role)
    ) != PERMISSION_EDIT:
        raise ForbiddenError("You do not have permission to debug this draft")
    return agent
