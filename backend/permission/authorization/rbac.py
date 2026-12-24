# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Role-based access control backed by ``role_permission_t``.

The decision logic lives in ``nexent.authz``; this module registers the
database loader and adapts the helper signatures used by backend callers.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Set

from contracts.access.roles import normalize_roles
from nexent.authz import Access
from nexent.authz import access as authz_access
from nexent.authz.access import permission_code
from nexent.authz import table as authz_table
from permission.authorization import store

logger = logging.getLogger(__name__)

# Register the database adapter as soon as the permissions package is imported.
store.register()


def _normalize(role) -> tuple[str, ...]:
    try:
        return normalize_roles(role, allow_empty=True)
    except ValueError:
        return ()


def _points_for(roles: Iterable[str], tenant_id: str | None = None) -> frozenset[str]:
    """Return the permission points for the roles; tests may replace this hook."""
    return authz_table.permissions_for(roles, tenant_id)


def refresh() -> None:
    """Reload the permission table; refresh errors propagate to the caller."""
    store.register()
    authz_table.refresh()


def publish_role_change() -> None:
    """Refresh this process and notify every replica to reload (best effort).

    Role writes call this after committing so other Management replicas and
    long-lived Runtime/Ops processes drop their stale snapshots on the next
    throttled version probe instead of serving revoked grants indefinitely.
    """
    refresh()
    store.bump_permission_revision()


def init_rbac() -> None:
    """Compatibility wrapper used by existing callers and operations endpoints."""
    try:
        refresh()
    except Exception:
        # A failed refresh keeps the previously loaded table; checks then use it.
        logger.exception("Failed to refresh RBAC cache; keeping the previous snapshot")


def _ensure_loaded() -> None:
    authz_table.ensure_loaded()


def has_permission(role, permission: str, tenant_id: str | None = None) -> bool:
    """Return whether the roles hold the lower-case permission point."""
    roles = _normalize(role)
    point = permission_code(permission)
    if not roles or not point:
        return False
    if authz_access.is_super_admin(roles):
        return True
    _ensure_loaded()
    return point in _points_for(roles, tenant_id)


def check_permission(role, permission: str, tenant_id: str | None = None) -> Access:
    """Return the three-state outcome (none / scoped / full scope)."""
    roles = _normalize(role)
    point = permission_code(permission)
    if not roles or not point:
        return Access.NONE
    if authz_access.is_super_admin(roles):
        return Access.FULL_SCOPE
    _ensure_loaded()
    granted = _points_for(roles, tenant_id)
    if point not in granted:
        return Access.NONE
    resource = point.split(":", 1)[0]
    if f"{resource}:full_scope" in granted:
        return Access.FULL_SCOPE
    return Access.SCOPED


# System-reserved operation points live outside the tenant role catalog but
# are still checked by frontend pages and ops endpoints. SU holds them all;
# listing them here keeps the SU effective-permission payload consistent with
# the backend's super-admin bypass.
SYSTEM_RESERVED_PERMISSIONS = frozenset({
    "ops.dashboard:read",
    "ops.dashboard:update",
    "ops.configuration:read",
    "ops.configuration:update",
})


def _super_admin_permissions() -> Set[str]:
    from permission.authorization.catalog import PERMISSION_POINT_CODES

    return set(PERMISSION_POINT_CODES) | set(SYSTEM_RESERVED_PERMISSIONS)


def get_role_permissions(role, tenant_id: str | None = None) -> Set[str]:
    """Return the permission set for a role (or the union for several roles)."""
    roles = _normalize(role)
    if not roles:
        return set()
    if authz_access.is_super_admin(roles):
        return _super_admin_permissions()
    _ensure_loaded()
    return set(_points_for(roles, tenant_id))


def permissions_for_roles(roles, tenant_id: str | None = None) -> Set[str]:
    """Return the union of permission points for already-normalized roles."""
    normalized = _normalize(roles)
    if not normalized:
        return set()
    if authz_access.is_super_admin(normalized):
        return _super_admin_permissions()
    _ensure_loaded()
    return set(_points_for(normalized, tenant_id))
