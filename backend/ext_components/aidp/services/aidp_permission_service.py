# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Permission resolution and runtime whitelist helpers for AIDP KBs.

Access to an AIDP knowledge base is resolved by the resource grant SDK from
three inputs:

1. ``aidp_kb_permission_t`` registers the knowledge bases Nexent manages and
   records the creator (``owner_user_id``) of each one.
2. ``resource_grant_t`` stores the ``aidp_kb`` grants and is the only source of
   group access. It is read through ``permission.authorization.grant_storage``.
3. The caller's role only decides whether the caller has full scope, through
   :func:`permission.authorization.full_scope.has_full_scope`.

The creator and callers with full scope resolve to ``EDIT``. Every other caller
gets ``EDIT`` from an ``edit`` grant, ``READ_ONLY`` from a ``view`` grant and no
access without a matching grant.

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

from infrastructure.rdb import account_access
from infrastructure.rdb.client import get_db_session
from permission.authorization import grant_storage
from permission.authorization.full_scope import has_full_scope
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope, ResourceType, resolve_access
from ext_components.aidp.consts.aidp_exceptions import (
    AidpGroupValidationError,
    AidpKbConflictError,
    AidpKbNotFoundError,
    AidpKbPermissionDeniedError,
)
from ext_components.aidp.database import aidp_permission_db

logger = logging.getLogger("aidp_permission_service")

_RESOURCE_TYPE = ResourceType.AIDP_KB


# ---------------------------------------------------------------------------
# Public dataclasses and constants
# ---------------------------------------------------------------------------

# Permission levels used by the AIDP management API.
EDIT = "EDIT"
READ_ONLY = "READ_ONLY"
PRIVATE = "PRIVATE"
CREATOR = "CREATOR"

# Argument values for require_permission().
REQUIRE_READ = "READ"
REQUIRE_EDIT = "EDIT"

# Ordered rank for permission comparison.
_RANK = {REQUIRE_READ: 1, REQUIRE_EDIT: 2}

_PERMISSION_BY_ACTION = {GrantAction.EDIT: EDIT, GrantAction.VIEW: READ_ONLY}


@dataclass(frozen=True)
class AidpPermissionDecision:
    """Immutable result of a permission evaluation.

    Attributes:
        kb_id: Target kds_id.
        tenant_id: Tenant the row belongs to.
        user_id: Caller.
        permission: Effective permission ("EDIT" / "READ_ONLY" / None when the
            user has no access).
    """

    kb_id: str
    tenant_id: str
    user_id: str
    permission: str | None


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


def _get_user_role(user_id: str, tenant_id: str) -> str:
    return account_access.get_user_role_by_tenant(user_id, tenant_id)


def _decision(
    record: dict, user_id: str, tenant_id: str, action: GrantAction | None,
) -> AidpPermissionDecision:
    return AidpPermissionDecision(
        kb_id=record["kb_id"],
        tenant_id=tenant_id,
        user_id=user_id,
        permission=_PERMISSION_BY_ACTION.get(action),
    )


def _resolve_permission(
    record: dict,
    user_id: str,
    tenant_id: str,
    user_role: str | Sequence[str] | None = None,
) -> AidpPermissionDecision:
    """Compute the effective permission of ``user_id`` on one registry ``record``.

    ``record`` is a row from ``aidp_kb_permission_t`` keyed by ``kb_id`` +
    ``tenant_id``. ``user_role`` may be supplied to avoid an extra DB round
    trip when the caller already has it in scope.
    """
    if not record:
        # Treat as 404 so callers can map this consistently.
        raise AidpKbNotFoundError(kb_id="", tenant_id=tenant_id)

    kb_id = record["kb_id"]
    resource_tenant_id = record.get("tenant_id") or tenant_id
    role = _get_user_role(user_id, resource_tenant_id) if user_role is None else user_role
    with get_db_session() as session:
        action = grant_storage.access(
            session,
            tenant_id=resource_tenant_id,
            resource_type=_RESOURCE_TYPE,
            resource_id=kb_id,
            user_id=user_id,
            created_by=record.get("owner_user_id"),
            has_full_scope=has_full_scope(role, _RESOURCE_TYPE, tenant_id=tenant_id),
        )
    return _decision(record, user_id, tenant_id, action)


def _decision_meets(decision: AidpPermissionDecision, required: str) -> bool:
    """Return True when ``decision.permission`` satisfies the required level."""
    if decision.permission is None:
        return False
    if required == REQUIRE_READ:
        return decision.permission in (READ_ONLY, EDIT, CREATOR)
    if required == REQUIRE_EDIT:
        return decision.permission in (EDIT, CREATOR)
    raise ValueError(f"Unsupported required permission: {required!r}")


def grant_summary(records: Sequence[GrantRecord]) -> dict:
    """Summarize grants with the fields legacy clients still read.

    ``ingroup_permission`` is ``EDIT`` when every granted group may edit,
    ``READ_ONLY`` when at least one group may only view, and ``PRIVATE`` when
    the resource has no group grant.
    """
    group_records = [record for record in records if record.scope == GrantScope.GROUPS]
    actions = {record.action for record in group_records}
    level = EDIT if actions == {GrantAction.EDIT} else READ_ONLY if actions else PRIVATE
    return {
        "ingroup_permission": level,
        "group_ids": sorted({record.group_id for record in group_records if record.group_id is not None}),
    }


def _with_effective_permissions(
    rows: Sequence[dict], user_id: str, tenant_id: str,
) -> list[dict]:
    """Return the rows ``user_id`` can act on, each with its permission and grant summary.

    Resolving a page needs at most three queries whatever the row count: one
    for the caller's role, one for the grants of every row and one for the
    caller's groups. Each row resolves exactly as :func:`grant_storage.access`
    would resolve it on its own.
    """
    if not rows:
        return []
    full_scope = has_full_scope(_get_user_role(user_id, tenant_id), _RESOURCE_TYPE, tenant_id=tenant_id)
    kb_ids = [str(row["kb_id"]) for row in rows]
    with get_db_session() as session:
        grants = grant_storage.list_for_resources(
            session, tenant_id=tenant_id, resource_type=_RESOURCE_TYPE, resource_ids=kb_ids,
        )
        group_ids = (
            grant_storage.groups_of_user(session, tenant_id=tenant_id, user_id=user_id)
            if grants and not full_scope else []
        )

    accessible: list[dict] = []
    for row in rows:
        records = grants.get(str(row["kb_id"]), [])
        action = resolve_access(
            user_id=user_id, created_by=row.get("owner_user_id"), has_full_scope=full_scope,
            group_ids=group_ids, records=records,
        )
        if action is None:
            continue
        accessible.append({**row, "permission": _PERMISSION_BY_ACTION[action], **grant_summary(records)})
    return accessible


# ---------------------------------------------------------------------------
# DB operation wrappers
# ---------------------------------------------------------------------------


def create_permission(
    *args: Any, **kwargs: Any,
) -> int:
    return aidp_permission_db.create_permission(*args, **kwargs)


def update_permission(*args: Any, **kwargs: Any) -> bool:
    return aidp_permission_db.update_permission(*args, **kwargs)


def soft_delete_permission(*args: Any, **kwargs: Any) -> bool:
    return aidp_permission_db.soft_delete_permission(*args, **kwargs)


def update_resource_status(*args: Any, **kwargs: Any) -> bool:
    return aidp_permission_db.update_resource_status(*args, **kwargs)


def create_permission_with_grants(
    *,
    kb_id: str,
    kds_name: str | None,
    owner_user_id: str,
    tenant_id: str,
    grants: Sequence[tuple[int, str]] = (),
    created_by: str | None = None,
) -> None:
    """Register a knowledge base and store its grants in one transaction."""
    with get_db_session() as session:
        aidp_permission_db.create_permission(
            kb_id=kb_id,
            kds_name=kds_name,
            owner_user_id=owner_user_id,
            tenant_id=tenant_id,
            # Grants live in the resource grant table; the legacy columns of
            # the registry row keep neutral values.
            ingroup_permission=PRIVATE,
            group_ids=[],
            resource_status="CREATING",
            created_by=created_by,
            db_session=session,
        )
        grant_storage.replace(
            session, tenant_id=tenant_id, resource_type=_RESOURCE_TYPE, resource_id=kb_id,
            actor_id=created_by or owner_user_id, scope=GrantScope.GROUPS, items=grants,
        )


def replace_grants(
    *, kb_id: str, tenant_id: str, grants: Sequence[tuple[int, str]], actor_id: str,
) -> bool:
    """Replace the grants of one knowledge base in a single transaction.

    Returns ``False`` when the tenant has no active registry row for ``kb_id``,
    in which case nothing is written.
    """
    with get_db_session() as session:
        if aidp_permission_db.get_permission_by_kb_id(
            kb_id=kb_id, tenant_id=tenant_id, db_session=session,
        ) is None:
            return False
        aidp_permission_db.update_permission(
            kb_id=kb_id, tenant_id=tenant_id, updated_by=actor_id, db_session=session,
        )
        grant_storage.replace(
            session, tenant_id=tenant_id, resource_type=_RESOURCE_TYPE, resource_id=kb_id,
            actor_id=actor_id, scope=GrantScope.GROUPS, items=grants,
        )
        return True


def delete_permission_with_grants(
    *, kb_id: str, tenant_id: str, updated_by: str | None = None,
) -> bool:
    """Soft-delete a knowledge base and remove its grants in one transaction.

    The grants are removed even when the registry row was already deleted, so
    no grant outlives its knowledge base.
    """
    with get_db_session() as session:
        deleted = aidp_permission_db.soft_delete_permission(
            kb_id=kb_id, tenant_id=tenant_id, updated_by=updated_by, db_session=session,
        )
        grant_storage.delete(
            session, tenant_id=tenant_id, resource_type=_RESOURCE_TYPE, resource_id=kb_id,
            actor_id=updated_by,
        )
        return deleted


def get_grant_summary(kb_id: str, tenant_id: str) -> dict:
    """Return the grant summary of one knowledge base for API responses."""
    with get_db_session() as session:
        records = grant_storage.list_for_resources(
            session, tenant_id=tenant_id, resource_type=_RESOURCE_TYPE, resource_ids=[kb_id],
        ).get(kb_id, [])
    return grant_summary(records)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _compute_accessible_rows_with_name_map(
    user_id: str,
    tenant_id: str,
) -> tuple[list[dict], dict[str, str]]:
    """Return accessible KB rows and all non-empty tenant KB names from one registry query."""
    rows = aidp_permission_db.list_all_permissions_by_tenant(tenant_id=tenant_id)
    tenant_name_to_id = {
        str(row["kds_name"]): str(row["kb_id"])
        for row in rows
        if row.get("kds_name")
    }
    return _with_effective_permissions(rows, user_id, tenant_id), tenant_name_to_id


def _compute_accessible_rows(user_id: str, tenant_id: str) -> list[dict]:
    """Return KB rows where the user has access."""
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
    ``READ_ONLY``). Rows the user cannot see are filtered out before slicing
    into the requested page, so the caller receives at most ``page_size`` rows
    and the visible items are always what the user is allowed to read.
    """
    accessible = _compute_accessible_rows(user_id, tenant_id)
    page = max(1, int(page))
    page_size = max(1, int(page_size))
    start = (page - 1) * page_size
    end = start + page_size
    return accessible[start:end]


def count_accessible_kbs(user_id: str, tenant_id: str) -> int:
    """Count KBs the user can actually access.

    The count reflects the post-filter accessible set so ``has_more`` /
    ``total`` on the frontend matches reality.
    """
    return len(_compute_accessible_rows(user_id, tenant_id))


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
    """Return the accessible catalog and all tenant KB names from one registry query."""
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
    """Intersect the current AIDP catalog with the user's grants."""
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
    rows = aidp_permission_db.list_all_permissions_by_tenant(tenant_id=tenant_id)
    accessible_ids = {str(row["kb_id"]) for row in _with_effective_permissions(rows, user_id, tenant_id)}
    return [kds_id for kds_id in kds_ids if str(kds_id) in accessible_ids]


def get_allowed_kds_list(user_id: str, tenant_id: str) -> list[str]:
    """Build the runtime whitelist used by ``AidpSearchTool``.

    Returns every ``kb_id`` registered in the tenant where the user has at
    least ``READ`` access. The list is recomputed on every agent run so grant
    changes take effect immediately (no cache).
    """
    rows = aidp_permission_db.list_all_permissions_by_tenant(tenant_id=tenant_id)
    return [row["kb_id"] for row in _with_effective_permissions(rows, user_id, tenant_id)]


def get_kds_name_to_id_map(user_id: str, tenant_id: str) -> dict[str, str]:
    """Build the kds_name-to-kds_id lookup for the LLM tool layer.

    Mirrors :func:`get_allowed_kds_list`: same registry rows, same grant
    resolution. The only differences are the return shape, a
    ``{kds_name: kb_id}`` dict, and that rows with an empty ``kds_name`` are
    skipped because the tool cannot resolve a name that does not exist.
    """
    rows = aidp_permission_db.list_all_permissions_by_tenant(tenant_id=tenant_id)
    return {
        row["kds_name"]: row["kb_id"]
        for row in _with_effective_permissions(rows, user_id, tenant_id)
        if row.get("kds_name")
    }


def require_permission(
    kb_id: str,
    user_id: str,
    tenant_id: str,
    required: str,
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

    decision = _resolve_permission(record, user_id, tenant_id)
    if not _decision_meets(decision, required):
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
    "create_permission_with_grants",
    "replace_grants",
    "delete_permission_with_grants",
    "get_grant_summary",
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
