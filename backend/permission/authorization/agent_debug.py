# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The single access decision and grant writing for Agents, shared by lists, forms, draft checks and run entry points."""

from collections.abc import Mapping, Sequence

from contracts.constants.constants import (
    ASSET_OWNER_ROLE,
    ASSET_OWNER_TENANT_ID,
    CAN_EDIT_ALL_USER_ROLES,
    PERMISSION_EDIT,
    PERMISSION_PRIVATE,
    PERMISSION_READ,
)
from contracts.errors.exceptions import AgentNotFoundError, ForbiddenError, WorkbenchError
from contracts.access.roles import has_any_role
from permission.authorization import grant_storage
from permission.authorization.full_scope import has_full_scope
from permission.authorization.grants import GrantAction, GrantScope, ResourceType, resolve_access

from infrastructure.rdb.account_access import get_user_role_by_tenant
from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id
from infrastructure.rdb.client import get_db_session


def _is_builtin(agent) -> bool:
    """Platform-built Agents are managed by the platform and never carry grants."""
    return agent.get("agent_origin") == "SYSTEM" or bool(agent.get("system_key"))


def _is_asset_agent(agent) -> bool:
    """Tell an Agent of the asset tenant, which follows the rule the Agent module keeps."""
    return agent.get("tenant_id") == ASSET_OWNER_TENANT_ID


def _apply_asset_rule(agent, grant, *, asset_owner: bool):
    """A granted Agent of the asset tenant stays read-only for every role but the Asset Owner."""
    if grant is not None and _is_asset_agent(agent) and not asset_owner:
        return GrantAction.VIEW
    return grant


def resolve_agent_grant(agent, *, user_id, user_role, session=None):
    """Return the caller's access to one Agent, or ``None`` when it holds no grant.

    Access comes from the unified grant table; the group columns on the Agent row
    are not consulted. Lists and the run entry checks use this answer, so an
    Agent without a grant is left out and cannot be run. Built-in Agents take no
    part in grants and are read-only for users. ``session`` is used as-is when
    supplied, otherwise a session is opened for the grant reads.
    """
    if has_any_role(user_role, CAN_EDIT_ALL_USER_ROLES):
        grant = GrantAction.EDIT
    elif _is_builtin(agent):
        grant = GrantAction.VIEW
    elif user_id and user_id == agent.get("created_by"):
        grant = GrantAction.EDIT
    elif has_full_scope(user_role, ResourceType.AGENT, tenant_id=agent.get("tenant_id")):
        # Custom full scope reaches shared Agents across groups, never private drafts.
        resource_id = str(agent.get("agent_id"))
        with get_db_session(session) as owned:
            records = grant_storage.list_for_resources(
                owned, tenant_id=agent.get("tenant_id") or "", resource_type=ResourceType.AGENT,
                resource_ids=[resource_id],
            )
        grant = GrantAction.EDIT if records.get(resource_id) else None
    else:
        with get_db_session(session) as owned:
            grant = grant_storage.access(
                owned,
                tenant_id=agent.get("tenant_id") or "",
                resource_type=ResourceType.AGENT,
                resource_id=str(agent.get("agent_id")),
                user_id=user_id,
                created_by=agent.get("created_by"),
                has_full_scope=False,
            )
    return _apply_asset_rule(agent, grant, asset_owner=has_any_role(user_role, {ASSET_OWNER_ROLE}))


def resolve_agent_grants(agents, *, user_id, user_role, session=None) -> dict:
    """Resolve many Agents with one grant query per tenant.

    Returns a map of ``agent_id`` to the caller's access; ``None`` means the Agent
    is not visible to the caller.
    """
    unrestricted = has_any_role(user_role, CAN_EDIT_ALL_USER_ROLES)
    asset_owner = has_any_role(user_role, {ASSET_OWNER_ROLE})
    results: dict = {}
    pending = []
    for agent in agents:
        if unrestricted:
            grant = GrantAction.EDIT
        elif _is_builtin(agent):
            grant = GrantAction.VIEW
        else:
            pending.append(agent)
            continue
        results[agent.get("agent_id")] = _apply_asset_rule(agent, grant, asset_owner=asset_owner)
    if not pending:
        return results
    by_tenant: dict = {}
    for agent in pending:
        by_tenant.setdefault(agent.get("tenant_id") or "", []).append(agent)
    with get_db_session(session) as owned:
        user_groups: dict = {}
        for tenant_id, rows in by_tenant.items():
            full_scope = has_full_scope(user_role, ResourceType.AGENT, tenant_id=tenant_id)
            records = grant_storage.list_for_resources(
                owned,
                tenant_id=tenant_id,
                resource_type=ResourceType.AGENT,
                resource_ids=[str(row.get("agent_id")) for row in rows],
            )
            for row in rows:
                resource_id = str(row.get("agent_id"))
                row_records = records.get(resource_id, [])
                if row_records and not full_scope and tenant_id not in user_groups:
                    user_groups[tenant_id] = set(
                        grant_storage.groups_of_user(owned, tenant_id=tenant_id, user_id=user_id)
                    )
                grant = resolve_access(
                    user_id=user_id,
                    created_by=row.get("created_by"),
                    has_full_scope=full_scope and bool(row_records),
                    group_ids=user_groups.get(tenant_id, ()),
                    records=row_records,
                )
                results[row.get("agent_id")] = _apply_asset_rule(row, grant, asset_owner=asset_owner)
    return results


def agent_permission_from_grant(grant) -> str | None:
    """Map an Agent access to the list permission: ``EDIT``, ``READ_ONLY`` or not visible."""
    if grant is None:
        return None
    return PERMISSION_EDIT if grant == GrantAction.EDIT else PERMISSION_READ


def require_agent_runnable(agent, *, user_id, user_role, session=None) -> None:
    """Deny a run with ``AGENT_NOT_RUNNABLE`` (403) when the caller holds no grant to ``agent``."""
    if resolve_agent_grant(agent, user_id=user_id, user_role=user_role, session=session) is None:
        raise WorkbenchError("AGENT_NOT_RUNNABLE", status_code=403)


def resolve_agent_list_permission(user_role, agent, user_id) -> str | None:
    """Return ``EDIT``, ``READ_ONLY`` or ``None`` for one Agent of a detail, update or grant-list check.

    The rule the Agent module keeps comes first: every role but the Asset Owner
    reads an Agent of the asset tenant, whether or not a grant exists. Every
    other answer is the caller's grant, and ``None`` denies the Agent.
    """
    if not has_any_role(user_role, {ASSET_OWNER_ROLE}) and _is_asset_agent(agent):
        return PERMISSION_READ
    return agent_permission_from_grant(resolve_agent_grant(agent, user_id=user_id, user_role=user_role))


_LEGACY_ACTIONS = {"EDIT": GrantAction.EDIT, "READ_ONLY": GrantAction.VIEW, "": GrantAction.VIEW}


def _field(source, name):
    """Read ``name`` from a request model or a plain mapping."""
    return source.get(name) if isinstance(source, Mapping) else getattr(source, name, None)


def _legacy_group_ids(value) -> list[int]:
    """Keep the order of a comma-separated string or a list of group IDs."""
    raw = value.split(",") if isinstance(value, str) else list(value or [])
    return [int(entry) for entry in (str(item).strip() for item in raw) if entry.isdigit()]


def agent_grant_items(source, existing=None) -> list[tuple[int, str]] | GrantScope | None:
    """Return the ``(group_id, action)`` pairs an Agent create or update request asks for.

    ``GrantScope.ALL`` represents tenant-wide view without a group list.
    ``None`` means the request carries no grant information, so existing grants
    stay untouched. ``grant`` wins over the legacy ``group_ids`` and
    ``ingroup_permission`` fields. A legacy update that sends only one of the two
    fields is completed from ``existing`` (the Agent's current columns) before
    conversion, mirroring how the row itself is patched.
    """
    grant = _field(source, "grant")
    if grant is not None:
        if _field(grant, "scope") == "all":
            return GrantScope.ALL
        return [
            (_field(item, "group_id"), _field(item, "action"))
            for item in (_field(grant, "items") or [])
        ]
    group_ids = _field(source, "group_ids")
    permission = _field(source, "ingroup_permission")
    if group_ids is None and not permission:
        return None
    if group_ids is None and existing is not None:
        group_ids = _field(existing, "group_ids")
    if not permission and existing is not None:
        permission = _field(existing, "ingroup_permission")
    action = _LEGACY_ACTIONS.get(str(permission or "").upper())
    return [(group_id, action) for group_id in dict.fromkeys(_legacy_group_ids(group_ids))] if action else []


def agent_grant_summary(items: Sequence[tuple[int, str]] | GrantScope) -> tuple[str, str]:
    """Return ``(group_ids, ingroup_permission)``, a conservative summary for clients that still read the columns."""
    if items is GrantScope.ALL:
        return "", PERMISSION_READ
    supported = [
        (group_id, action) for group_id, action in items if action in {GrantAction.VIEW, GrantAction.EDIT}
    ]
    if not supported:
        return "", PERMISSION_PRIVATE
    permission = (
        PERMISSION_EDIT if all(action == GrantAction.EDIT for _, action in supported) else PERMISSION_READ
    )
    return ",".join(str(group_id) for group_id, _ in supported), permission


def read_agent_grant_items(session, *, tenant_id: str, agent_id: int) -> list[dict] | GrantScope:
    """Return an Agent's group grants as the ``items`` of a ``grant`` object."""
    records = grant_storage.list_for_resource(
        session, tenant_id=tenant_id, resource_type=ResourceType.AGENT, resource_id=str(agent_id),
    )
    if any(record.scope == GrantScope.ALL for record in records):
        return GrantScope.ALL
    return [
        {"group_id": record.group_id, "action": record.action.value}
        for record in records if record.scope == GrantScope.GROUPS and record.group_id is not None
    ]


def replace_agent_grant(session, *, agent_id: int, tenant_id: str, actor_id: str, items) -> tuple[str, str]:
    """Write an Agent's group grants in the caller's transaction and return the summary columns.

    Access is decided from the grant table only; the two Agent columns hold the
    returned summary for older clients.
    """
    grant_storage.replace(
        session,
        tenant_id=tenant_id,
        resource_type=ResourceType.AGENT,
        resource_id=str(agent_id),
        actor_id=actor_id,
        scope=GrantScope.ALL if items is GrantScope.ALL else GrantScope.GROUPS,
        items=[] if items is GrantScope.ALL else items,
    )
    return agent_grant_summary(items)


def authorize_debug_version(agent_id: int, version_no: int, user_id: str, tenant_id: str) -> dict:
    """Return the Agent version when the caller may debug it, otherwise raise."""
    agent = search_agent_info_by_agent_id(agent_id, tenant_id, version_no)
    if agent.get("tenant_id") != tenant_id:
        raise AgentNotFoundError("agent not found")
    role = get_user_role_by_tenant(user_id=user_id, tenant_id=tenant_id)
    grant = resolve_agent_grant(agent, user_id=user_id, user_role=role)
    if grant is None:
        raise ForbiddenError("Agent is not accessible to the current identity")
    if version_no == 0 and grant != GrantAction.EDIT:
        raise ForbiddenError("You do not have permission to debug this draft")
    return agent
