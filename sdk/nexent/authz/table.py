# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""In-memory role permission table: tenant -> role -> permission points.

The table is published as an immutable snapshot. Permission checks read the
current snapshot without taking a lock; the first load and every refresh build
a complete new snapshot and swap it in one step, so a check always sees one
consistent table.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterable, Mapping
from typing import Any, Callable

logger = logging.getLogger(__name__)

_FULL_SCOPE_SUFFIX = ":full_scope"


class PermissionTableUnavailable(RuntimeError):
    """Raised when the permission table cannot be loaded or refreshed."""


def _normalize_point(permission_type: str, permission_subtype: str) -> str:
    return f"{permission_type}:{permission_subtype}".strip().lower()


class PermissionTable:
    """Immutable snapshot of role permission points grouped by tenant and role."""

    def __init__(self, layers: Mapping[str, Mapping[str, frozenset[str]]]) -> None:
        self._layers = {
            str(tenant or ""): {
                str(role).strip().upper(): frozenset(points)
                for role, points in roles.items()
                if str(role).strip()
            }
            for tenant, roles in layers.items()
        }
        self._cache: dict[tuple[str, tuple[str, ...]], frozenset[str]] = {}
        self._cache_lock = threading.Lock()

    def permissions_for(self, roles: Iterable[str], tenant_id: str | None = None) -> frozenset[str]:
        """Return the union of points for the roles, tenant layer first.

        Built-in roles live in the tenant-less layer and apply to every tenant;
        custom roles live in their own tenant layer. A role is looked up in the
        caller's tenant first and falls back to the built-in layer.
        """
        normalized = tuple(
            sorted({str(role).strip().upper() for role in roles if str(role).strip()})
        )
        tenant = str(tenant_id or "")
        cache_key = (tenant, normalized)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        tenant_layer = self._layers.get(tenant, {})
        builtin_layer = self._layers.get("", {})
        points: set[str] = set()
        for role in normalized:
            role_points = tenant_layer.get(role)
            if role_points is None:
                role_points = builtin_layer.get(role)
            if role_points is None and not tenant_id:
                # Legacy callers that do not pass a tenant still resolve custom
                # roles: role ids are issued from one global sequence.
                for layer in self._layers.values():
                    if role in layer:
                        role_points = layer[role]
                        break
            if role_points:
                points.update(role_points)
        result = frozenset(points)
        with self._cache_lock:
            self._cache[cache_key] = result
        return result


_LOADER: Callable[[], Iterable[Mapping[str, Any]]] | None = None
_TABLE: PermissionTable | None = None
_LOCK = threading.RLock()


def configure(loader: Callable[[], Iterable[Mapping[str, Any]]]) -> None:
    """Register the service-owned function that reads ``role_permission_t``."""
    global _LOADER
    _LOADER = loader


register_loader = configure


def _build_table(records: Iterable[Mapping[str, Any]]) -> PermissionTable:
    layers: dict[str, dict[str, set[str]]] = {}
    for record in records:
        if str(record.get("permission_category") or "") != "RESOURCE":
            continue
        role = str(record.get("user_role") or "").strip().upper()
        permission_type = str(record.get("permission_type") or "").strip()
        permission_subtype = str(record.get("permission_subtype") or "").strip()
        if not role or not permission_type or not permission_subtype:
            continue
        tenant = str(record.get("tenant_id") or "")
        layers.setdefault(tenant, {}).setdefault(role, set()).add(
            _normalize_point(permission_type, permission_subtype)
        )
    return PermissionTable(
        {
            tenant: {role: frozenset(points) for role, points in roles.items()}
            for tenant, roles in layers.items()
        }
    )


def load() -> None:
    """Read the whole table with one loader call and publish it in one step.

    Raises when the loader is missing or the read fails; the previously
    published table, if any, stays in place.
    """
    global _TABLE
    if _LOADER is None:
        raise PermissionTableUnavailable("Permission table loader is not registered")
    table = _build_table(_LOADER())
    with _LOCK:
        _TABLE = table
    logger.info(
        "Authorization table loaded: %d tenant layers, %d built-in roles",
        len(table._layers),
        len(table._layers.get("", {})),
    )


def refresh() -> None:
    """Reload the table and swap it in; errors propagate to the caller."""
    with _LOCK:
        load()


def ensure_loaded() -> None:
    """Load the table on first use; concurrent first calls read the database once."""
    if _TABLE is not None:
        return
    if _LOADER is None:
        logger.warning("Permission table loader is not registered; checks fail closed")
        return
    with _LOCK:
        if _TABLE is not None:
            return
        try:
            load()
        except Exception:
            # Keep the table empty (fail closed) and retry on the next request.
            logger.exception("Failed to load the authorization table; checks fail closed")


def permissions_for(roles: Iterable[str], tenant_id: str | None = None) -> frozenset[str]:
    """Return the union of permission points for the roles."""
    ensure_loaded()
    table = _TABLE
    if table is None:
        return frozenset()
    return table.permissions_for(roles, tenant_id)


def is_loaded() -> bool:
    """Whether a table snapshot has been published at least once."""
    return _TABLE is not None


def reset() -> None:
    """Drop the current snapshot and loader; used by tests."""
    global _TABLE, _LOADER
    with _LOCK:
        _TABLE = None
        _LOADER = None
