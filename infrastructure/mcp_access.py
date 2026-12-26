# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The single access decision and grant writing for MCP services, shared by lists, forms and selection lists."""

from collections.abc import Mapping, Sequence

from contracts.constants.constants import PERMISSION_EDIT, PERMISSION_PRIVATE, PERMISSION_READ
from permission.authorization import grant_storage
from permission.authorization.full_scope import has_full_scope
from permission.authorization.grants import GrantAction, GrantScope, ResourceType, resolve_access

from infrastructure.rdb.client import get_db_session


def mcp_created_by(record) -> str | None:
    """Return the user who created an MCP record."""
    return record.get("created_by") or record.get("user_id")


def resolve_mcp_grant(record, *, user_id, user_role, session=None):
    """Return the caller's access to one MCP service, or ``None`` when it holds no grant.

    Access comes from the unified grant table; the group columns on the record
    are not consulted. A service without a grant is visible to its creator and
    to full-scope roles only. ``session`` is used as-is when supplied,
    otherwise a session is opened for the grant reads.
    """
    if has_full_scope(user_role, ResourceType.MCP, tenant_id=record.get("tenant_id")):
        return GrantAction.EDIT
    with get_db_session(session) as owned:
        return grant_storage.access(
            owned,
            tenant_id=record.get("tenant_id") or "",
            resource_type=ResourceType.MCP,
            resource_id=str(record.get("mcp_id")),
            user_id=user_id,
            created_by=mcp_created_by(record),
            has_full_scope=False,
        )


def resolve_mcp_grants(records, *, tenant_id, user_id, user_role, session=None) -> dict:
    """Resolve many MCP services of one tenant with one grant query.

    Returns a map of ``mcp_id`` to the caller's access; a missing ``mcp_id``
    means the service is not visible to the caller.
    """
    full_scope = has_full_scope(user_role, ResourceType.MCP, tenant_id=tenant_id)
    results: dict = {}
    pending = []
    for record in records:
        if full_scope or (user_id and user_id == mcp_created_by(record)):
            results[record.get("mcp_id")] = GrantAction.EDIT
        else:
            pending.append(record)
    if not pending:
        return results
    with get_db_session(session) as owned:
        records_by_id = grant_storage.list_for_resources(
            owned,
            tenant_id=tenant_id,
            resource_type=ResourceType.MCP,
            resource_ids=[str(row.get("mcp_id")) for row in pending],
        )
        group_ids: set = set()
        groups_loaded = False
        for row in pending:
            row_records = records_by_id.get(str(row.get("mcp_id")), [])
            if row_records and not groups_loaded and all(record.scope == GrantScope.GROUPS for record in row_records):
                group_ids = set(grant_storage.groups_of_user(owned, tenant_id=tenant_id, user_id=user_id))
                groups_loaded = True
            results[row.get("mcp_id")] = resolve_access(
                user_id=user_id,
                created_by=mcp_created_by(row),
                has_full_scope=False,
                group_ids=group_ids,
                records=row_records,
            )
    return results


def mcp_permission_from_grant(grant) -> str | None:
    """Map an MCP access to the list permission: ``EDIT``, ``READ_ONLY`` or not visible."""
    if grant is None:
        return None
    return PERMISSION_EDIT if grant == GrantAction.EDIT else PERMISSION_READ


_LEGACY_ACTIONS = {"EDIT": GrantAction.EDIT, "READ_ONLY": GrantAction.VIEW, "": GrantAction.VIEW}


def _field(source, name):
    """Read ``name`` from a request model or a plain mapping."""
    return source.get(name) if isinstance(source, Mapping) else getattr(source, name, None)


def _legacy_group_ids(value) -> list[int]:
    """Keep the order of a comma-separated string or a list of group IDs."""
    raw = value.split(",") if isinstance(value, str) else list(value or [])
    return [int(entry) for entry in (str(item).strip() for item in raw) if entry.isdigit()]


def mcp_grant_items(source, existing=None) -> list[tuple[int, str]] | GrantScope | None:
    """Return the ``(group_id, action)`` pairs an MCP create or update request asks for.

    ``GrantScope.ALL`` represents tenant-wide view without a group list.
    ``None`` means the request carries no grant information, so existing grants
    stay untouched. ``grant`` wins over the legacy ``group_ids`` and
    ``ingroup_permission`` fields. A legacy update that sends only one of the two
    fields is completed from ``existing`` (the record's current columns) before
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


def mcp_grant_summary(items: Sequence[tuple[int, str]] | GrantScope) -> tuple[str, str]:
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


def replace_mcp_grant(session, *, mcp_id: int, tenant_id: str, actor_id: str, items) -> tuple[str, str]:
    """Write an MCP service's group grants in the caller's transaction and return the summary columns.

    Access is decided from the grant table only; the two record columns hold
    the returned summary for older clients.
    """
    grant_storage.replace(
        session,
        tenant_id=tenant_id,
        resource_type=ResourceType.MCP,
        resource_id=str(mcp_id),
        actor_id=actor_id,
        scope=GrantScope.ALL if items is GrantScope.ALL else GrantScope.GROUPS,
        items=[] if items is GrantScope.ALL else items,
    )
    return mcp_grant_summary(items)


def share_mcp_with_tenant(session, *, mcp_id: int, tenant_id: str, actor_id: str) -> None:
    """Give every user of the tenant edit access to one MCP service.

    Platform-managed services use this so that a service an official Agent
    depends on stays available to the whole tenant.
    """
    grant_storage.share_with_tenant(
        session, tenant_id=tenant_id, resource_type=ResourceType.MCP, resource_id=str(mcp_id), actor_id=actor_id,
    )
