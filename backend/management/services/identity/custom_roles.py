# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Custom role management: validation, persistence and user assignment."""

import logging
from typing import Any, Dict, List, Optional

from infrastructure.rdb.client import get_db_session
from sqlalchemy import func, select, text

from contracts.errors.exceptions import ForbiddenError, NotFoundException, ValidationError
from contracts.access.roles import roles_from_record
from management.services.identity.display import enrich_cas_usernames
from management.db.identity.custom_role import (
    count_custom_roles_in_session,
    custom_role_name_exists_in_session,
    get_role_permission_rows,
    get_role_record,
    get_role_users,
    list_role_records,
    next_custom_role_id,
    role_is_in_use,
    role_options,
)
from infrastructure.rdb.membership import api_only_account, locked_members
from management.db.identity.models import Role
from infrastructure.rdb.account_record import RolePermission
from management.db.identity.roles import write_roles
from permission.authorization.catalog import MENUS, PERMISSION_POINT_CODES, PERMISSION_POINTS, is_valid_permission
from permission.authorization.catalog.tab_visibility import HIDDEN_TAB, HIDEABLE_TABS
from permission.authorization.rbac import permissions_for_roles, publish_role_change as refresh_permissions
from permission.authorization.roles import is_su_or_asset_owner, is_super_admin, is_tenant_admin


logger = logging.getLogger(__name__)

MAX_CUSTOM_ROLES_PER_TENANT = 50
_FIXED_MENU_ROUTES = ("/workbench", "/newchat", "/agent-tasks")
_ALLOWED_MENU_ROUTES = frozenset(menu.route for menu in MENUS) | frozenset(_FIXED_MENU_ROUTES)


def _require_role_manager(actor_roles, tenant_id: str, actor_tenant_id: str) -> None:
    if is_super_admin(actor_roles):
        return
    if not is_tenant_admin(actor_roles):
        raise ForbiddenError("Only administrators can manage roles")
    if actor_tenant_id != tenant_id:
        raise ForbiddenError("Cannot manage roles of another tenant")


def _normalize_role_name(value: Optional[str]) -> str:
    name = (value or "").strip()
    if not name:
        raise ValidationError("Role name is required")
    if len(name) > 50:
        raise ValidationError("Role name is too long")
    if any(ord(char) < 32 or char in "<>" for char in name):
        raise ValidationError("Role name contains invalid characters")
    return name


def _split_permission(code: str) -> tuple[str, str] | None:
    normalized = (code or "").strip().lower()
    if not is_valid_permission(normalized):
        logger.warning("Ignoring unknown permission point %s", code)
        return None
    resource, action = normalized.split(":", 1)
    return resource, action


_POINT_REQUIRES = {point.code: point.requires for point in PERMISSION_POINTS}


def _complete_permission_dependencies(permissions: List[str]) -> List[str]:
    """Close the permission set over the catalog's dependency rules.

    The role editor auto-adds dependencies but lets the user save an
    incomplete set after a warning. The service is the authoritative gate:
    a stored grant must always carry the prerequisites its operations are
    checked against (e.g. agent:edit needs agent:view and model:use),
    otherwise the role saves yet real operations fail. Both create and
    update flow through _save_permissions, so one closure covers both.
    """
    completed: list[str] = []
    seen: set[str] = set()
    pending = [(code or "").strip().lower() for code in permissions]
    while pending:
        code = pending.pop(0)
        if not code or code in seen or not is_valid_permission(code):
            continue
        seen.add(code)
        completed.append(code)
        pending.extend(_POINT_REQUIRES.get(code, ()))
    return completed


def _save_permissions(session, role_id: str, tenant_id: str, permissions: List[str], menus: List[str],
                      hidden_tabs: Optional[List[str]] = None) -> None:
    session.query(RolePermission).filter(RolePermission.user_role == role_id).delete()
    seen = set()
    for code in _complete_permission_dependencies(permissions):
        split = _split_permission(code)
        if split is None or split in seen:
            continue
        seen.add(split)
        resource, action = split
        session.add(RolePermission(user_role=role_id, permission_category="RESOURCE",
                                   permission_type=resource, permission_subtype=action,
                                   tenant_id=tenant_id))
    for route in dict.fromkeys(menus or []):
        if route not in _ALLOWED_MENU_ROUTES:
            logger.warning("Ignoring unknown menu route %s", route)
            continue
        session.add(RolePermission(user_role=role_id, permission_category="VISIBILITY",
                                   permission_type="LEFT_NAV_MENU", permission_subtype=route,
                                   tenant_id=tenant_id))
    for tab in dict.fromkeys(hidden_tabs or []):
        if tab not in HIDEABLE_TABS:
            raise ValidationError("Unknown menu tab")
        session.add(RolePermission(user_role=role_id, permission_category="VISIBILITY",
                                   permission_type=HIDDEN_TAB, permission_subtype=tab,
                                   tenant_id=tenant_id))


def _role_detail(role: Dict[str, Any]) -> Dict[str, Any]:
    """Attach the effective permission and menu rows of a role.

    Every role reads the same way in the editor. ADMIN and OPS keep system
    functions beyond the catalog, so their detail reports the effective grant
    a signed-in user actually holds (the whole catalog for ADMIN) plus the
    catalog menus, instead of the raw rows with legacy or ops-only entries.
    """
    rows = get_role_permission_rows(role["role_id"])
    hidden_tabs = [
        row["permission_subtype"] for row in rows
        if row.get("permission_category") == "VISIBILITY" and row.get("permission_type") == HIDDEN_TAB
    ]
    if role.get("is_builtin") and role.get("role_id") in ("ADMIN", "OPS"):
        granted = permissions_for_roles([role["role_id"]], role.get("tenant_id"))
        permissions = sorted(code for code in granted if code in PERMISSION_POINT_CODES)
        if role["role_id"] == "ADMIN":
            menus = sorted(menu.route for menu in MENUS)
        else:
            menus = sorted({
                row["permission_subtype"] for row in rows
                if row.get("permission_category") == "VISIBILITY"
                and row.get("permission_type") == "LEFT_NAV_MENU"
                and row["permission_subtype"] in _ALLOWED_MENU_ROUTES
            })
        return {**role, "permissions": permissions, "menus": menus, "hidden_tabs": hidden_tabs}
    permissions = [
        f"{row['permission_type']}:{row['permission_subtype']}"
        for row in rows
        if row.get("permission_category") == "RESOURCE"
    ]
    menus = [
        row["permission_subtype"]
        for row in rows
        if row.get("permission_category") == "VISIBILITY" and row.get("permission_type") == "LEFT_NAV_MENU"
    ]
    return {**role, "permissions": permissions, "menus": menus, "hidden_tabs": hidden_tabs}


def _load_role(role_id: str, tenant_id: str) -> Dict[str, Any]:
    role = get_role_record(role_id, tenant_id)
    if not role:
        raise NotFoundException(f"Role {role_id} not found")
    return _role_detail(role)


def list_roles(actor_roles, tenant_id: str, actor_tenant_id: str, *, search=None, role_type="all",
               page=None, page_size=None, sort_by=None, sort_order="asc"):
    _require_role_manager(actor_roles, tenant_id, actor_tenant_id)
    return list_role_records(
        tenant_id,
        search=search,
        role_type=role_type,
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_order=sort_order,
    )


def get_role_detail(actor_roles, role_id: str, tenant_id: str, actor_tenant_id: str) -> Dict[str, Any]:
    _require_role_manager(actor_roles, tenant_id, actor_tenant_id)
    return _load_role(role_id, tenant_id)


def list_role_members(actor_roles, role_id: str, tenant_id: str, actor_tenant_id: str, page: int,
                      page_size: int, search=None, group_ids: Optional[List[int]] = None):
    _require_role_manager(actor_roles, tenant_id, actor_tenant_id)
    if not get_role_record(role_id, tenant_id):
        raise NotFoundException(f"Role {role_id} not found")
    result = get_role_users(role_id, page, page_size, search, tenant_id, group_ids)
    # Identity enrichment belongs to the service layer, not the DB adapter.
    enrich_cas_usernames(result["users"], {"cas_username": "user_id"})
    return result


def _locked_role(session, role_id: str, tenant_id: str) -> Role:
    role = session.execute(
        select(Role).where(Role.role_id == role_id).with_for_update()
    ).scalars().first()
    if not role or role.delete_flag != "N":
        raise NotFoundException(f"Role {role_id} not found")
    if role.is_builtin:
        raise ForbiddenError("Built-in roles are read-only")
    if role.tenant_id != tenant_id:
        raise NotFoundException(f"Role {role_id} not found")
    return role


def _append_role(session, target, tenant_id: str, role_id: str, actor_id: str) -> bool:
    if not target or target["tenant_id"] != tenant_id:
        raise ValidationError("Users must belong to the tenant")
    current = roles_from_record(target)
    if role_id in current:
        return False
    if is_su_or_asset_owner(current):
        raise ValidationError("Special identities cannot receive additional roles")
    if api_only_account(session, target["user_id"]):
        raise ValidationError("API-only identities require a single role")
    write_roles(session, target, (*current, role_id), actor_id)
    return True


def bind_role_users(actor_roles, role_id: str, tenant_id: str, actor_id: str,
                    actor_tenant_id: str, user_ids: List[str]) -> Dict[str, Any]:
    """Append the role to each eligible member, preserving concurrent changes."""
    _require_role_manager(actor_roles, tenant_id, actor_tenant_id)
    bound, skipped, failed = [], [], []
    with get_db_session() as session:
        members = locked_members(session, user_ids)
        _locked_role(session, role_id, tenant_id)
        for user_id in dict.fromkeys(user_ids):
            try:
                changed = _append_role(session, members.get(user_id), tenant_id, role_id, actor_id)
            except ValidationError as exc:
                failed.append({"user_id": user_id, "message": str(exc)})
            else:
                (bound if changed else skipped).append(user_id)
    logger.info("Role binding actor=%s tenant=%s role=%s added=%s", actor_id, tenant_id, role_id, bound)
    return {"bound": bound, "skipped": skipped, "failed": failed}


def unbind_role_user(actor_roles, role_id: str, tenant_id: str, actor_id: str,
                     actor_tenant_id: str, user_id: str) -> Dict[str, Any]:
    """Remove one role while preserving at least one membership role."""
    _require_role_manager(actor_roles, tenant_id, actor_tenant_id)
    with get_db_session() as session:
        target = locked_members(session, [user_id]).get(user_id)
        _locked_role(session, role_id, tenant_id)
        if not target or target["tenant_id"] != tenant_id:
            raise NotFoundException("User not found")
        current = roles_from_record(target)
        remaining = [role for role in current if role != role_id]
        if not remaining:
            raise ValidationError("A user must keep at least one role")
        if len(remaining) != len(current):
            write_roles(session, target, remaining, actor_id)
    logger.info("Role unbinding actor=%s tenant=%s role=%s user=%s", actor_id, tenant_id, role_id, user_id)
    return {"user_id": user_id, "roles": remaining}


def get_role_options(actor_roles, tenant_id: str, actor_tenant_id: str) -> List[Dict[str, Any]]:
    """Role choices for user editing, invitations and virtual accounts."""
    _require_role_manager(actor_roles, tenant_id, actor_tenant_id)
    return role_options(tenant_id)


def create_role(actor_roles, tenant_id: str, actor_id: str, actor_tenant_id: str, *,
                role_name: str, description: Optional[str], permissions: List[str],
                menus: List[str], user_ids: List[str], hidden_tabs: Optional[List[str]] = None) -> Dict[str, Any]:
    _require_role_manager(actor_roles, tenant_id, actor_tenant_id)
    role_name = _normalize_role_name(role_name)

    with get_db_session() as session:
        session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"tenant-role:{tenant_id}"})
        if custom_role_name_exists_in_session(session, tenant_id, role_name):
            raise ValidationError("Role name already exists")
        if count_custom_roles_in_session(session, tenant_id) >= MAX_CUSTOM_ROLES_PER_TENANT:
            raise ValidationError("Custom role limit reached")
        role_id = next_custom_role_id(session)
        session.add(Role(role_id=role_id, tenant_id=tenant_id, role_name=role_name,
                         description=description, is_builtin=False, created_by=actor_id, updated_by=actor_id))
        session.flush()
        _save_permissions(session, role_id, tenant_id, permissions, menus, hidden_tabs)
        if user_ids:
            targets = locked_members(session, user_ids)
            for user_id in dict.fromkeys(user_ids):
                _append_role(session, targets.get(user_id), tenant_id, role_id, actor_id)
    refresh_permissions()
    logger.info("Created custom role %s for tenant %s by %s", role_id, tenant_id, actor_id)
    return _load_role(role_id, tenant_id)


def update_role(actor_roles, role_id: str, tenant_id: str, actor_id: str, actor_tenant_id: str, *,
                role_name: Optional[str], description: Optional[str], permissions: Optional[List[str]],
                menus: Optional[List[str]], hidden_tabs: Optional[List[str]] = None) -> Dict[str, Any]:
    _require_role_manager(actor_roles, tenant_id, actor_tenant_id)
    role = get_role_record(role_id, tenant_id)
    if not role:
        raise NotFoundException(f"Role {role_id} not found")
    if role["is_builtin"]:
        raise ForbiddenError("Built-in roles cannot be edited")
    new_name = _normalize_role_name(role["role_name"] if role_name is None else role_name)
    with get_db_session() as session:
        session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"tenant-role:{tenant_id}"})
        if custom_role_name_exists_in_session(session, tenant_id, new_name, exclude_role_id=role_id):
            raise ValidationError("Role name already exists")
        entity = _locked_role(session, role_id, tenant_id)
        entity.role_name = new_name
        entity.description = description if description is not None else entity.description
        entity.updated_by = actor_id
        entity.update_time = func.now()
        if permissions is not None or menus is not None or hidden_tabs is not None:
            existing = _role_detail(role) if None in (permissions, menus, hidden_tabs) else {}
            _save_permissions(
                session,
                role_id,
                tenant_id,
                permissions if permissions is not None else existing["permissions"],
                menus if menus is not None else existing["menus"],
                hidden_tabs if hidden_tabs is not None else existing["hidden_tabs"],
            )
    refresh_permissions()
    return _load_role(role_id, tenant_id)


def delete_role(actor_roles, role_id: str, tenant_id: str, actor_id: str, actor_tenant_id: str) -> None:
    _require_role_manager(actor_roles, tenant_id, actor_tenant_id)
    with get_db_session() as session:
        entity = _locked_role(session, role_id, tenant_id)
        if role_is_in_use(session, role_id, tenant_id):
            raise ValidationError("Role is in use and cannot be deleted")
        entity.delete_flag = "Y"
        entity.updated_by = actor_id
        session.query(RolePermission).filter(RolePermission.user_role == role_id).delete()
    refresh_permissions()


def is_assignable_custom_role(role_id: str, tenant_id: str) -> bool:
    """Whether the role is a live custom role of the tenant."""
    if not role_id or not role_id.startswith("R"):
        return False
    role = get_role_record(role_id, tenant_id)
    return bool(role and not role["is_builtin"])
