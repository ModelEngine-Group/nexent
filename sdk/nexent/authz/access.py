# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Permission decisions with the three outcomes used across the product."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import Enum

from .roles import is_super_admin
from .table import permissions_for

_FULL_SCOPE_SUFFIX = ":full_scope"


class Access(str, Enum):
    """Outcome of a permission check."""

    NONE = "none"
    SCOPED = "has_permission"
    FULL_SCOPE = "full_scope"


@dataclass(frozen=True)
class PermissionResult:
    """Three-state outcome plus the operator groups when the scope is limited.

    ``groups`` is only populated for ``Access.SCOPED``; business modules use it
    to join the grant table. Results with full scope or no permission never
    carry groups.
    """

    access: Access
    groups: tuple[int, ...] = field(default_factory=tuple)

    def __bool__(self) -> bool:
        return self.access is not Access.NONE


def permission_code(permission) -> str:
    """Accept a permission point object or its code string."""
    if permission is None:
        return ""
    return str(getattr(permission, "code", permission)).strip().lower()


def _resource_of(permission: str) -> str:
    return permission.split(":", 1)[0]


def check(roles: Iterable[str], permission: str, tenant_id: str | None = None) -> Access:
    """Return whether the roles lack, partially hold, or fully hold a permission.

    Holding ``<resource>:full_scope`` upgrades a held point to the full-scope
    outcome. A full-scope point for one resource never affects another one.
    """
    point = permission_code(permission)
    if not point:
        return Access.NONE
    if is_super_admin(roles):
        return Access.FULL_SCOPE
    granted = permissions_for(roles, tenant_id)
    if point not in granted:
        return Access.NONE
    if f"{_resource_of(point)}{_FULL_SCOPE_SUFFIX}" in granted:
        return Access.FULL_SCOPE
    return Access.SCOPED


def resolve(
    roles: Iterable[str],
    permission: str,
    *,
    groups: Iterable[int] | None = None,
    tenant_id: str | None = None,
) -> PermissionResult:
    """Resolve a permission point into one of the three outcomes."""
    access = check(roles, permission, tenant_id)
    if access is Access.SCOPED:
        return PermissionResult(access=access, groups=tuple(int(group) for group in (groups or ())))
    return PermissionResult(access=access)


def has_permission(roles: Iterable[str], permission: str, tenant_id: str | None = None) -> bool:
    """Whether the roles hold the exact permission point."""
    return check(roles, permission, tenant_id) is not Access.NONE


def allows(roles: Iterable[str], permission: str, tenant_id: str | None = None) -> bool:
    """Binary helper used inside business logic: it only answers yes or no."""
    return has_permission(roles, permission, tenant_id)


def require(
    roles: Iterable[str],
    permission: str,
    *,
    alternative: str | None = None,
    groups: Iterable[int] | None = None,
    tenant_id: str | None = None,
) -> bool:
    """Whether the roles hold the permission or the optional alternative."""
    if has_permission(roles, permission, tenant_id):
        return True
    return bool(alternative) and has_permission(roles, alternative, tenant_id)


def can_access_full_scope(roles: Iterable[str], resource: str, tenant_id: str | None = None) -> bool:
    """Whether the roles hold ``<resource>:full_scope``."""
    resource_key = (resource or "").strip().lower()
    if not resource_key:
        return False
    return f"{resource_key}{_FULL_SCOPE_SUFFIX}" in permissions_for(roles, tenant_id)
