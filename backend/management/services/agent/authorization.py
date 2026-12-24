# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.


from management.db.identity.user_tenant import get_user_tenant_in_tenant
from permission.authorization.rbac import has_permission
from contracts.access.roles import roles_from_record
from typing import Any

from contracts.constants.constants import (
    CAN_EDIT_ALL_USER_ROLES,
    PERMISSION_EDIT,
    PERMISSION_PRIVATE,
)
from contracts.errors.exceptions import (
    AgentDraftEditError,
    AgentNotFoundError,
    ForbiddenError,
)
from contracts.access.roles import has_any_role
from permission.authorization.roles import is_tenant_admin
from permission.authorization.agent_debug import (
    authorize_debug_version,
    has_agent_group_access,
)
from permission.authorization.rbac import has_permission
from management.db.agent.repository import (
    is_system_agent,
    query_agent_records_for_nl2agent,
)
from management.db.identity.user_tenant import get_user_role_by_tenant
from permission.authorization.agent_debug import resolve_agent_list_permission


def require_agent_draft_edit(
    *,
    agent_id: int,
    tenant_id: str,
    user_id: str,
) -> dict[str, Any]:
    """Return an editable version-zero Agent record or raise a stable error."""

    records = query_agent_records_for_nl2agent(
        agent_id=agent_id,
        tenant_id=tenant_id,
    )
    if not records:
        raise AgentDraftEditError("agent_not_found")

    draft = next((record for record in records if record.get("version_no") == 0), None)
    if draft is None:
        raise AgentDraftEditError("agent_not_draft")
    if draft.get("delete_flag") == "Y":
        raise AgentDraftEditError("agent_deleted")

    user_role = get_user_role_by_tenant(user_id=user_id, tenant_id=tenant_id)
    # One tenant-scoped full-scope decision drives both the EDIT badge and the
    # group-range check; the legacy built-in set keeps its legacy reach.
    can_edit_all = has_permission(user_role, "agent:full_scope", tenant_id=tenant_id)
    widen_groups = can_edit_all or has_any_role(user_role, CAN_EDIT_ALL_USER_ROLES)
    permission = resolve_agent_list_permission(
        user_role=user_role,
        agent=draft,
        user_id=user_id,
        can_edit_all=widen_groups,
        private_bypass=is_tenant_admin(user_role),
    )
    if permission != PERMISSION_EDIT:
        raise AgentDraftEditError("agent_read_only")
    is_owner = str(draft.get("created_by")) == str(user_id)
    # Another user's PRIVATE draft stays creator-only even for custom
    # full-scope roles; built-in tenant administrators keep the legacy reach.
    if (
        not is_owner
        and draft.get("ingroup_permission") == PERMISSION_PRIVATE
        and not is_tenant_admin(user_role)
    ):
        raise AgentDraftEditError("agent_read_only")
    # Whole-catalog identities skip the group lookup; group-scoped roles keep
    # the legacy membership check (PRIVATE stays creator-only inside it).
    if not widen_groups and not is_owner and not has_agent_group_access(draft, user_id, tenant_id):
        raise AgentDraftEditError("agent_read_only")
    return draft


def require_external_relation_edit(local_agent_id: int, tenant_id: str, user_id: str) -> None:
    """Require a tenant-owned, editable ordinary parent before relationship writes."""
    try:
        require_agent_draft_edit(agent_id=local_agent_id, tenant_id=tenant_id, user_id=user_id)
    except AgentDraftEditError as exc:
        if exc.code == "agent_read_only":
            raise ForbiddenError("You do not have permission to edit this agent") from exc
        raise AgentNotFoundError("agent not found") from exc
    if is_system_agent(local_agent_id, tenant_id) is True:
        raise ForbiddenError("System Agent is managed by the platform")


def can_create_resource(user_id: str, tenant_id: str, permission: str) -> bool:
    membership = get_user_tenant_in_tenant(user_id, tenant_id)
    try:
        return has_permission(roles_from_record(membership), permission)
    except ValueError:
        return False
