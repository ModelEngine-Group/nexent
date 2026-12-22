# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Built-in role contracts shared by identity and authorization boundaries."""

import re
from collections.abc import Iterable, Mapping

CUSTOM_ROLE_PATTERN = re.compile(r"^R\d+$")

# Roles allowed to create, update, move and delete tenant groups.
# Business code must call has_any_role with this constant instead of role literals.
GROUP_MANAGE_ROLES = frozenset({"SU", "ADMIN"})

ORDINARY_ROLES = frozenset({"ADMIN", "DEV", "USER", "OPS"})
SPECIAL_ROLES = frozenset({"SU", "ASSET_OWNER"})
ROLE_ORDER = ("SU", "ADMIN", "DEV", "USER", "OPS", "ASSET_OWNER")
INVITATION_ROLES = {
    "ADMIN_INVITE": ("ADMIN",),
    "DEV_INVITE": ("DEV",),
    "USER_INVITE": ("USER",),
    "ASSET_OWNER_INVITE": ("ASSET_OWNER",),
}


def normalize_roles(
    value, *, ordinary_only: bool = False, allow_empty: bool = False, allow_custom: bool = True
) -> tuple[str, ...]:
    """Validate complete role sets; never silently discard retired or unknown roles.

    Custom role ids use the ``R<number>`` form and are kept after the built-in
    roles in input order. Their existence and tenant are validated by callers
    that own role assignment.
    """
    if isinstance(value, str):
        values = (value,)
    elif value is None:
        values = ()
    elif isinstance(value, Iterable) and not isinstance(value, (bytes, Mapping)):
        values = tuple(value)
    else:
        raise ValueError("Roles must be a list of built-in role codes")
    if any(not isinstance(role, str) or not role.strip() for role in values):
        raise ValueError("Roles must not contain empty values")
    ordered: list[str] = []
    for role in values:
        code = role.strip().upper()
        if code not in ordered:
            ordered.append(code)
    custom = [code for code in ordered if CUSTOM_ROLE_PATTERN.match(code)]
    builtin = {code for code in ordered if not CUSTOM_ROLE_PATTERN.match(code)}
    if custom and not allow_custom:
        raise ValueError("Custom roles are not allowed here")
    allowed = ORDINARY_ROLES if ordinary_only else ORDINARY_ROLES | SPECIAL_ROLES
    if builtin - allowed:
        raise ValueError("Unknown or retired role")
    if not ordered and not allow_empty:
        raise ValueError("At least one role is required")
    if builtin & SPECIAL_ROLES and len(builtin | set(custom)) != 1:
        raise ValueError("Special identities cannot be combined with ordinary roles")
    return tuple([role for role in ROLE_ORDER if role in builtin] + custom)


def roles_from_record(record: Mapping | None) -> tuple[str, ...]:
    """Use the array as authority, with single-role fallback only for unmigrated records."""
    if not record:
        return ()
    values = record.get("user_roles", record.get("roles"))
    if values is None:
        values = record.get("user_role") or record.get("role")
    return normalize_roles(values, allow_empty=True)


def has_any_role(value, allowed: Iterable[str]) -> bool:
    """Fail closed for malformed identities while allowing legacy single-role callers."""
    try:
        return bool(set(normalize_roles(value, allow_empty=True)) & set(allowed))
    except ValueError:
        return False


def primary_role(value, preferred: str | None = None) -> str:
    """Return a compatibility display value, never an authorization decision."""
    roles = normalize_roles(value)
    return preferred if preferred in roles else roles[0]


def invitation_roles(record: Mapping) -> tuple[str, ...]:
    """Resolve old invitation types without guessing a role for unknown new types."""
    value = record.get("roles")
    if value is None:
        value = INVITATION_ROLES.get(record.get("code_type"))
    return normalize_roles(value)
