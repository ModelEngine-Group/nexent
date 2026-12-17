# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Permission resolution and runtime whitelist helpers for AIDP KBs (v7.1).

This module composes three inputs to decide whether a user may act on a
given AIDP knowledge base:

1. ``aidp_kb_permission_t`` (the active ``kb_id -> group_ids`` mapping).
2. The user's role within the tenant (``user_tenant_t.user_role``).
3. The user's group memberships within the tenant (a join through
   ``tenant_group_info_t`` so we never leak cross-tenant group IDs).

Decision order:
    1. Creator (matches ``owner_user_id``) -> EDIT.
    2. ``PRIVATE`` -> no access for every non-creator, including management
       roles.
    3. USER with a group intersection -> READ_ONLY.
    4. Management roles (SU/ADMIN/ASSET_OWNER) -> EDIT for shared KBs.
    5. DEV with a group intersection -> ``ingroup_permission``.
    6. Empty ``group_ids`` or no intersection -> no access.

Errors raised here map to HTTP status codes in ``aidp_mgmt_app``:
* ``AidpKbNotFoundError`` -> 404
* ``AidpKbPermissionDeniedError`` -> 403
* ``AidpKbConflictError`` -> 409
* ``AidpGroupValidationError`` -> 400
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from contracts.constants.constants import CAN_EDIT_ALL_USER_ROLES
from permissions.rbac import has_permission
from infrastructure.rdb import account_access
from contracts.roles import has_any_role
from ext_components.aidp.consts.aidp_exceptions import (
    AidpGroupValidationError,
    AidpKbConflictError,
    AidpKbNotFoundError,
    AidpKbPermissionDeniedError,
)
from ext_components.aidp.database import aidp_permission_db

logger = logging.getLogger("aidp_permission_service")


# ---------------------------------------------------------------------------
# Public dataclasses
# ---------------------------------------------------------------------------

# Permission levels used internally; mirrors the v7.1 matrix.
EDIT = "EDIT"
READ_ONLY = "READ_ONLY"
PRIVATE = "PRIVATE"
CREATOR = "CREATOR"

# Argument values for require_permission().
REQUIRE_READ = "READ"
REQUIRE_EDIT = "EDIT"

# Ordered rank for permission comparison.
_RANK = {REQUIRE_READ: 1, REQUIRE_EDIT: 2}


@dataclass(frozen=True)
class AidpPermissionDecision:
    """Immutable result of a permission evaluation.

    Attributes:
        kb_id: Target kds_id.
        tenant_id: Tenant the row belongs to.
        user_id: Caller.
        permission: Effective permission ("EDIT" / "READ_ONLY" / "CREATOR" /
            None when the user has no access).
        is_management_role: True when the decision was made via
            ``CAN_EDIT_ALL_USER_ROLES``.
        matched_group_ids: Group IDs that matched the user's memberships.
            Empty tuple when access came from creator or management role.
    """

    kb_id: str
    tenant_id: str
    user_id: str
    permission: str | None
    is_management_role: bool
    matched_group_ids: tuple[int, ...]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parse_group_ids(raw: Any) -> list[int]:
    """Normalise ``group_ids`` from JSONB or comma-separated text into ints."""
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        return [int(item.strip()) for item in raw.split(",") if item.strip()]
    if isinstance(raw, Iterable):
        return [int(item) for item in raw]
    raise ValueError(f"Unsupported group_ids payload: {type(raw).__name__}")


def _validate_group_ids_strict(
    group_ids: Sequence[int], tenant_id: str
) -> list[int]:
    """Reject any ``group_ids`` that are not part of ``tenant_id``.

    Differs from :func:`filter_tenant_group_ids` in that it raises an error
    for the first mismatch instead of silently dropping invalid IDs.
    """
    if not group_ids:
        return []
    valid = set(account_access.filter_tenant_group_ids(list(group_ids), tenant_id))
    invalid = [int(g) for g in group_ids if int(g) not in valid]
    if invalid:
        raise AidpGroupValidationError(invalid_ids=invalid, tenant_id=tenant_id)
    return [int(g) for g in group_ids]


def _get_user_role(user_id: str, tenant_id: str) -> tuple[str, ...]:
    return account_access.get_user_role_by_tenant(user_id, tenant_id)


def _get_user_groups(user_id: str, tenant_id: str) -> list[int]:
    return account_access.query_group_ids_by_user_in_tenant(user_id, tenant_id)


def _resolve_permission(
    record: dict,
    user_id: str,
    tenant_id: str,
    user_groups: Sequence[int] | None = None,
    user_role: str | Sequence[str] | None = None,
) -> AidpPermissionDecision:
    """Compute effective permission using the matrix described in the module docstring.

    ``record`` is a row from ``aidp_kb_permission_t`` keyed by ``kb_id`` +
    ``tenant_id``. ``user_groups`` and ``user_role`` may be supplied to avoid
    extra DB round trips when callers already have them in scope.
    """
    if not record:
        # Treat as 404 so callers can map this consistently.
        raise AidpKbNotFoundError(kb_id="", tenant_id=tenant_id)

    kb_id = record["kb_id"]
    owner_user_id = record.get("owner_user_id")
    ingroup_permission = record.get("ingroup_permission") or READ_ONLY
    record_groups = set(_parse_group_ids(record.get("group_ids")))

    role = _get_user_role(user_id, tenant_id) if user_role is None else user_role
    user_only = has_any_role(role, {"USER"}) and not has_any_role(
        role, CAN_EDIT_ALL_USER_ROLES | {"DEV"}
    )

    if owner_user_id and owner_user_id == user_id:
        return AidpPermissionDecision(
            kb_id=kb_id,
            tenant_id=tenant_id,
            user_id=user_id,
            permission=EDIT,
            is_management_role=False,
            matched_group_ids=tuple(),
        )

    if ingroup_permission == PRIVATE:
        return AidpPermissionDecision(
            kb_id=kb_id,
            tenant_id=tenant_id,
            user_id=user_id,
            permission=None,
            is_management_role=False,
            matched_group_ids=tuple(),
        )

    if has_permission(role, "aidp_kb:full_scope", tenant_id=tenant_id):
        return AidpPermissionDecision(
            kb_id=kb_id,
            tenant_id=tenant_id,
            user_id=user_id,
            permission=EDIT,
            is_management_role=True,
            matched_group_ids=tuple(),
        )

    if not record_groups or not has_permission(role, "aidp_kb:view", tenant_id=tenant_id):
        return AidpPermissionDecision(
            kb_id=kb_id,
            tenant_id=tenant_id,
            user_id=user_id,
            permission=None,
            is_management_role=False,
            matched_group_ids=tuple(),
        )

    user_group_set = (
        set(int(g) for g in user_groups)
        if user_groups is not None
        else set(_get_user_groups(user_id, tenant_id))
    )
    matched = sorted(record_groups & user_group_set)
    if not matched:
        return AidpPermissionDecision(
            kb_id=kb_id,
            tenant_id=tenant_id,
            user_id=user_id,
            permission=None,
            is_management_role=False,
            matched_group_ids=tuple(),
        )

    return AidpPermissionDecision(
        kb_id=kb_id,
        tenant_id=tenant_id,
        user_id=user_id,
        permission=READ_ONLY if user_only else ingroup_permission,
        is_management_role=False,
        matched_group_ids=tuple(matched),
    )


def _decision_meets(decision: AidpPermissionDecision, required: str) -> bool:
    """Return True when ``decision.permission`` satisfies the required level."""
    if decision.permission is None:
        return False
    if required == REQUIRE_READ:
        return decision.permission in (READ_ONLY, EDIT, CREATOR)
    if required == REQUIRE_EDIT:
        return decision.permission in (EDIT, CREATOR)
    raise ValueError(f"Unsupported required permission: {required!r}")


# ---------------------------------------------------------------------------
# DB operation wrappers
# ---------------------------------------------------------------------------


def create_permission(*args: Any, **kwargs: Any) -> int:
    return aidp_permission_db.create_permission(*args, **kwargs)


def update_permission(*args: Any, **kwargs: Any) -> bool:
    return aidp_permission_db.update_permission(*args, **kwargs)


def soft_delete_permission(*args: Any, **kwargs: Any) -> bool:
    return aidp_permission_db.soft_delete_permission(*args, **kwargs)


def update_resource_status(*args: Any, **kwargs: Any) -> bool:
    return aidp_permission_db.update_resource_status(*args, **kwargs)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _compute_accessible_rows_with_name_map(
    user_id: str,
    tenant_id: str,
) -> tuple[list[dict], dict[str, str]]:
    """Return accessible KB rows and all non-empty tenant KB names from one query."""
    rows = aidp_permission_db.list_all_permissions_by_tenant(tenant_id=tenant_id)
    user_groups = _get_user_groups(user_id, tenant_id)
    role = _get_user_role(user_id, tenant_id)
    accessible: list[dict] = []
    tenant_name_to_id = {
        str(row["kds_name"]): str(row["kb_id"])
        for row in rows
        if row.get("kds_name")
    }
    for row in rows:
        decision = _resolve_permission(row, user_id, tenant_id, user_groups, role)
        # Drop rows the user cannot see: PRIVATE, not-in-group, or empty
        # group_ids all produce ``permission is None`` here.
        if decision.permission is None:
            continue
        new_row = dict(row)
        new_row["permission"] = decision.permission
        accessible.append(new_row)
    return accessible, tenant_name_to_id


def _compute_accessible_rows(user_id: str, tenant_id: str) -> list[dict]:
    """Return KB rows where the user has non-null permission."""
    accessible, _ = _compute_accessible_rows_with_name_map(user_id, tenant_id)
    return accessible


def get_accessible_kbs(
    user_id: str,
    tenant_id: str,
    page: int = 1,
    page_size: int = 10,
) -> list[dict]:
    """Return KBs the user can access, filtered AND paginated.

    Each row carries the effective ``permission`` string (``EDIT`` /
    ``READ_ONLY`` / ``CREATOR``) computed via :func:`_resolve_permission`.
    Rows the user cannot see (PRIVATE / not-in-group / creator-only) are
    filtered out before slicing into the requested page, so the caller
    receives at most ``page_size`` rows and the visible items are always
    what the user is allowed to read.
    """
    accessible = _compute_accessible_rows(user_id, tenant_id)
    page = max(1, int(page))
    page_size = max(1, int(page_size))
    start = (page - 1) * page_size
    end = start + page_size
    return accessible[start:end]


def count_accessible_kbs(user_id: str, tenant_id: str) -> int:
    """Count KBs the user can actually access.

    The previous implementation returned the tenant KB total and let the
    page-level filter drop invisible rows, which broke pagination totals
    when the user lacked access to many KBs in the tenant. Now the count
    reflects the post-filter accessible set so ``has_more`` / ``total``
    on the frontend matches reality.
    """
    accessible = _compute_accessible_rows(user_id, tenant_id)
    return len(accessible)


def _intersect_accessible_rows(
    remote_items: Sequence[dict],
    local_rows: Sequence[dict],
) -> list[dict]:
    """Intersect remote catalog order with the supplied local permission rows."""
    local_by_id = {str(row["kb_id"]): row for row in local_rows}
    protected_local_fields = (
        "tenant_id",
        "owner_user_id",
        "ingroup_permission",
        "group_ids",
        "permission",
    )

    intersection: list[dict] = []
    seen_ids: set[str] = set()
    for remote_item in remote_items:
        if not isinstance(remote_item, dict):
            continue
        raw_kds_id = remote_item.get("kds_id") or remote_item.get("id")
        if raw_kds_id is None:
            continue
        kds_id = str(raw_kds_id)
        if kds_id in seen_ids:
            continue
        local_row = local_by_id.get(kds_id)
        if local_row is None:
            continue

        merged = {**local_row, **remote_item}
        for field in protected_local_fields:
            if field in local_row:
                merged[field] = local_row[field]
        merged["kb_id"] = kds_id
        merged["kds_id"] = kds_id
        intersection.append(merged)
        seen_ids.add(kds_id)
    return intersection


def intersect_accessible_kbs_with_name_map(
    remote_items: Sequence[dict],
    user_id: str,
    tenant_id: str,
) -> tuple[list[dict], dict[str, str]]:
    """Return the accessible catalog and all tenant KB names from one permission query."""
    local_rows, tenant_name_to_id = _compute_accessible_rows_with_name_map(
        user_id,
        tenant_id,
    )
    return _intersect_accessible_rows(remote_items, local_rows), tenant_name_to_id


def intersect_accessible_kbs(
    remote_items: Sequence[dict],
    user_id: str,
    tenant_id: str,
) -> list[dict]:
    """Intersect the current AIDP catalog with the user's local permissions."""
    accessible_rows, _ = intersect_accessible_kbs_with_name_map(
        remote_items,
        user_id,
        tenant_id,
    )
    return accessible_rows


def filter_accessible_kds(
    kds_ids: Sequence[str],
    user_id: str,
    tenant_id: str,
    *,
    required: str = REQUIRE_READ,
) -> list[str]:
    """Preserve ``kds_ids`` order while dropping IDs below ``required``."""
    if not kds_ids:
        return []
    user_groups = _get_user_groups(user_id, tenant_id)
    role = _get_user_role(user_id, tenant_id)

    allowed: list[str] = []
    for kds_id in kds_ids:
        record = _get_permission_record(kb_id=kds_id, tenant_id=tenant_id)
        if record is None:
            continue
        decision = _resolve_permission(record, user_id, tenant_id, user_groups, role)
        if _decision_meets(decision, required):
            allowed.append(kds_id)
    return allowed


def get_allowed_kds_list(user_id: str, tenant_id: str) -> list[str]:
    """Build the runtime whitelist used by ``AidpSearchTool``.

    Returns the subset of ``kb_ids`` in the tenant where the user has at least
    ``READ`` access. The list is recomputed every agent run so permission
    changes take effect immediately (no cache).
    """
    rows = aidp_permission_db.list_permissions_by_tenant(
        tenant_id=tenant_id, page=1, page_size=200
    )
    user_groups = _get_user_groups(user_id, tenant_id)
    role = _get_user_role(user_id, tenant_id)

    allowed: list[str] = []
    for row in rows:
        decision = _resolve_permission(row, user_id, tenant_id, user_groups, role)
        if _decision_meets(decision, REQUIRE_READ):
            allowed.append(row["kb_id"])
    return allowed


def get_kds_name_to_id_map(user_id: str, tenant_id: str) -> dict[str, str]:
    """Build the kds_name-to-kds_id lookup for the LLM tool layer.

    Mirrors :func:`get_allowed_kds_list` exactly: same DB query, same user
    group and role resolution, same ``_resolve_permission`` + REQUIRE_READ
    gate. The only difference is the return shape — a ``{kds_name: kb_id}``
    dict instead of a flat list — and rows with an empty ``kds_name`` are
    skipped (the tool cannot resolve a name that does not exist).
    """
    rows = aidp_permission_db.list_permissions_by_tenant(
        tenant_id=tenant_id, page=1, page_size=200
    )
    user_groups = _get_user_groups(user_id, tenant_id)
    role = _get_user_role(user_id, tenant_id)

    kds_map: dict[str, str] = {}
    for row in rows:
        kb_id = row["kb_id"]
        kds_name = row.get("kds_name")
        if not kds_name:
            continue
        decision = _resolve_permission(row, user_id, tenant_id, user_groups, role)
        if _decision_meets(decision, REQUIRE_READ):
            kds_map[kds_name] = kb_id
    return kds_map


def require_permission(
    kb_id: str,
    user_id: str,
    tenant_id: str,
    required: str,
    *,
    action: str | None = None,
) -> AidpPermissionDecision:
    """Assert that ``user_id`` has at least ``required`` access on ``kb_id``.

    Raises:
        AidpKbNotFoundError: When no active row matches ``(kb_id, tenant_id)``.
        AidpKbPermissionDeniedError: When the row exists but the user lacks
            the required permission.
    """
    if required not in _RANK:
        raise ValueError(f"Unsupported required permission: {required!r}")

    record = _get_permission_record(kb_id=kb_id, tenant_id=tenant_id)
    if record is None:
        raise AidpKbNotFoundError(kb_id=kb_id, tenant_id=tenant_id)

    role = _get_user_role(user_id, tenant_id)
    decision = _resolve_permission(record, user_id, tenant_id, user_role=role)
    point = action or ("edit" if required == REQUIRE_EDIT else "view")
    if not _decision_meets(decision, required) or not has_permission(
        role, f"aidp_kb:{point}", tenant_id=tenant_id,
    ):
        logger.info(
            "Aidp permission denied: user=%s tenant=%s kb=%s required=%s have=%s",
            user_id, tenant_id, kb_id, required, decision.permission,
        )
        raise AidpKbPermissionDeniedError(
            kb_id=kb_id, user_id=user_id, required=required,
        )
    return decision


__all__ = [
    "AidpPermissionDecision",
    "READ_ONLY",
    "EDIT",
    "PRIVATE",
    "CREATOR",
    "REQUIRE_READ",
    "REQUIRE_EDIT",
    "AidpKbNotFoundError",
    "AidpKbPermissionDeniedError",
    "AidpKbConflictError",
    "AidpGroupValidationError",
    "create_permission",
    "update_permission",
    "soft_delete_permission",
    "update_resource_status",
    "filter_accessible_kds",
    "get_accessible_kbs",
    "count_accessible_kbs",
    "intersect_accessible_kbs",
    "intersect_accessible_kbs_with_name_map",
    "get_allowed_kds_list",
    "get_kds_name_to_id_map",
    "require_permission",
]


def _get_permission_record(
    *, kb_id: str, tenant_id: str
) -> dict | None:
    """Look up the active permission row for ``(kb_id, tenant_id)``.

    This indirection exists so unit tests can patch the permission service
    without depending on the ``aidp_permission_db`` module reference held
    at import time (which may be replaced by other conftests).
    """
    return aidp_permission_db.get_permission_by_kb_id(
        kb_id=kb_id, tenant_id=tenant_id
    )
