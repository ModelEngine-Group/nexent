# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Role-based public helpers shared by backend and frontend semantics.

Only the built-in role codes participate in role checks; custom role ids are
authorization data and never grant a built-in role identity. These helpers are
for features that stay reserved to built-in roles; features open to custom
roles are checked by permission point instead.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

SUPER_ADMIN = "SU"
TENANT_ADMIN = "ADMIN"
DEVELOPER = "DEV"
ORDINARY_USER = "USER"
OPS = "OPS"
ASSET_OWNER = "ASSET_OWNER"

BUILTIN_ROLES = (SUPER_ADMIN, TENANT_ADMIN, DEVELOPER, ORDINARY_USER, OPS, ASSET_OWNER)
SPECIAL_ROLES = (SUPER_ADMIN, ASSET_OWNER)
_CUSTOM_ROLE = re.compile(r"^R\d+$")


def _normalized(roles: Iterable[str] | str | None) -> set[str]:
    """Normalize roles and fail closed for unknown or mixed special identities."""
    if roles is None:
        return set()
    if isinstance(roles, str):
        values = [roles]
    else:
        values = list(roles)
    normalized = set()
    for role in values:
        code = str(role).strip().upper()
        if not code:
            continue
        if code not in BUILTIN_ROLES and not _CUSTOM_ROLE.match(code):
            return set()
        normalized.add(code)
    if normalized.intersection(SPECIAL_ROLES) and len(normalized) != 1:
        return set()
    return normalized


def is_super_admin(roles: Iterable[str] | str | None) -> bool:
    return SUPER_ADMIN in _normalized(roles)


def is_tenant_admin(roles: Iterable[str] | str | None) -> bool:
    """Tenant administrators: the ADMIN role, plus the platform super admin."""
    return bool(_normalized(roles) & {TENANT_ADMIN, SUPER_ADMIN})


def is_operations_only(roles: Iterable[str] | str | None) -> bool:
    """Only the OPS role, without any other role."""
    return _normalized(roles) == {OPS}


def is_operations_or_super_admin(roles: Iterable[str] | str | None) -> bool:
    return bool(_normalized(roles) & {OPS, SUPER_ADMIN})


def is_asset_owner(roles: Iterable[str] | str | None) -> bool:
    return ASSET_OWNER in _normalized(roles)


def is_su_or_asset_owner(roles: Iterable[str] | str | None) -> bool:
    return bool(_normalized(roles) & {SUPER_ADMIN, ASSET_OWNER})


def is_ops(roles: Iterable[str] | str | None) -> bool:
    """Whether OPS is among the roles, regardless of other roles."""
    return OPS in _normalized(roles)


def is_developer(roles: Iterable[str] | str | None) -> bool:
    return DEVELOPER in _normalized(roles)


def is_ordinary_user(roles: Iterable[str] | str | None) -> bool:
    """Whether the roles include an ordinary end-user role (USER or DEV)."""
    return bool(_normalized(roles) & {ORDINARY_USER, DEVELOPER})


def has_any_role(roles: Iterable[str] | str | None, allowed: Iterable[str]) -> bool:
    return bool(_normalized(roles) & _normalized(allowed))


def is_admin_or_super_admin(roles: Iterable[str] | str | None) -> bool:
    """Compatibility alias for administrative operations reserved to ADMIN and SU."""
    return is_tenant_admin(roles)


def can_access_tenant(
    roles: Iterable[str] | str | None,
    own_tenant_id: str | None,
    target_tenant_id: str | None,
) -> bool:
    """Super admins may operate any tenant; every other role stays in its own."""
    if is_super_admin(roles):
        return True
    return bool(own_tenant_id) and own_tenant_id == target_tenant_id
