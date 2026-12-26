# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Database access for role definitions and their permission records."""

from typing import Any, Dict, List, Optional

from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.orm import as_dict
from sqlalchemy import func, select, text

from contracts.access.roles import CUSTOM_ROLE_PATTERN, ORDINARY_ROLES
from management.db.identity.models import Role
from infrastructure.rdb.account_record import RolePermission, TenantGroupInfo, TenantGroupUser, UserAccount, UserTenant


# Roles that may appear in the role list and role options. Super admin and
# asset owner are managed by deployment and invitation flows, not here.
# Derived from the shared role contract so there is one built-in vocabulary.
BUILTIN_ROLE_IDS = tuple(sorted(ORDINARY_ROLES))


def _role_to_dict(role: Role, user_count: int = 0) -> Dict[str, Any]:
    data = as_dict(role)
    data["user_count"] = user_count
    data.pop("delete_flag", None)
    # The technical primary key is storage-only; callers reference role_id.
    data.pop("role_record_id", None)
    return data


def _active_members(tenant_id: str):
    return select(UserTenant.user_id).where(UserTenant.tenant_id == tenant_id, UserTenant.delete_flag == "N")


def _member_counts(session, tenant_id: str) -> dict[str, int]:
    assigned = select(func.unnest(UserAccount.user_roles).label("role_id")).where(
        UserAccount.delete_flag == "N", UserAccount.user_id.in_(_active_members(tenant_id))
    ).subquery()
    return dict(session.execute(select(assigned.c.role_id, func.count()).group_by(assigned.c.role_id)).all())


def role_is_in_use(session, role_id: str, tenant_id: str) -> bool:
    assigned = select(UserAccount.user_id).where(
        UserAccount.delete_flag == "N", UserAccount.user_id.in_(_active_members(tenant_id)),
        UserAccount.user_roles.contains([role_id]),
    )
    return bool(session.scalar(select(assigned.exists())))


def custom_roles_available(session, tenant_id: str, roles) -> bool:
    """Keep assigned roles live until the membership transaction completes."""
    custom = {code for code in roles if CUSTOM_ROLE_PATTERN.fullmatch(code)}
    if not custom:
        return True
    active = session.scalars(
        select(Role.role_id).where(
            Role.role_id.in_(custom), Role.tenant_id == tenant_id, Role.is_builtin.is_(False), Role.delete_flag == "N"
        ).order_by(Role.role_id).with_for_update(read=True)
    )
    return set(active) == custom


def list_role_records(
    tenant_id: str,
    *,
    search: Optional[str] = None,
    role_type: str = "all",
    page: Optional[int] = None,
    page_size: Optional[int] = None,
    sort_by: Optional[str] = None,
    sort_order: str = "asc",
) -> Dict[str, Any]:
    """List built-in and custom roles visible to a tenant."""
    with get_db_session() as session:
        conditions = [Role.delete_flag == "N"]
        if role_type == "builtin":
            conditions.append(Role.is_builtin.is_(True))
        elif role_type == "custom":
            conditions.append(Role.tenant_id == tenant_id)
        else:
            conditions.append((Role.is_builtin.is_(True)) | (Role.tenant_id == tenant_id))
        if search:
            conditions.append(Role.role_name.ilike(f"%{search}%"))
        if role_type != "custom":
            conditions.append(Role.role_id.in_(BUILTIN_ROLE_IDS) | (Role.is_builtin.is_(False)))
        query = select(Role).where(*conditions).order_by(
            Role.is_builtin.desc(), Role.create_time.asc(), Role.role_id.asc()
        )
        roles = session.execute(query).scalars().all()
        counts = _member_counts(session, tenant_id)
        data = [_role_to_dict(role, counts.get(role.role_id, 0)) for role in roles]
        if sort_by in ("user_count", "create_time", "update_time"):
            reverse = sort_order == "desc"

            def sort_key(item: Dict[str, Any]):
                value = item.get(sort_by)
                if sort_by == "user_count":
                    return int(value or 0)
                # Audit timestamps are timezone-aware datetimes; ISO text keeps
                # the ordering stable for both datetime and string values.
                return value.isoformat() if hasattr(value, "isoformat") else str(value or "")

            data.sort(key=sort_key, reverse=reverse)
        total = len(data)
        if page is not None and page_size is not None:
            start = (page - 1) * page_size
            data = data[start:start + page_size]
        return {"roles": data, "total": total}


def get_role_record(role_id: str, tenant_id: str) -> Optional[Dict[str, Any]]:
    with get_db_session() as session:
        role = session.execute(select(Role).where(Role.role_id == role_id)).scalars().first()
        if not role or role.delete_flag != "N":
            return None
        if not role.is_builtin and role.tenant_id != tenant_id:
            return None
        if role.is_builtin and role.role_id not in BUILTIN_ROLE_IDS:
            return None
        return _role_to_dict(role, _member_counts(session, tenant_id).get(role.role_id, 0))


def get_role_permission_rows(role_id: str) -> List[Dict[str, Any]]:
    with get_db_session() as session:
        rows = session.execute(
            select(RolePermission).where(RolePermission.user_role == role_id)
        ).scalars().all()
        return [as_dict(row) for row in rows]


def get_role_users(
    role_id: str,
    page: int,
    page_size: int,
    search: str | None,
    tenant_id: str,
    group_ids: Optional[List[int]] = None,
) -> Dict[str, Any]:
    with get_db_session() as session:
        conditions = [
            UserAccount.delete_flag == "N", UserAccount.user_roles.contains([role_id]),
            UserAccount.user_id.in_(_active_members(tenant_id)),
        ]
        if search:
            conditions.append(UserAccount.user_email.ilike(f"%{search}%"))
        memberships = (
            select(TenantGroupUser.user_id, TenantGroupUser.group_id)
            .join(TenantGroupInfo, TenantGroupInfo.group_id == TenantGroupUser.group_id)
            .where(
                TenantGroupUser.delete_flag == "N",
                TenantGroupInfo.tenant_id == tenant_id,
                TenantGroupInfo.delete_flag == "N",
            )
        )
        if group_ids:
            matching_users = memberships.with_only_columns(TenantGroupUser.user_id).where(
                TenantGroupUser.group_id.in_(group_ids)
            )
            conditions.append(UserAccount.user_id.in_(matching_users))
        base = select(UserAccount).where(*conditions)
        total = session.execute(select(func.count()).select_from(base.subquery())).scalar_one()
        accounts = session.execute(
            base.order_by(UserAccount.user_id).offset((page - 1) * page_size).limit(page_size)
        ).scalars().all()
        role_ids = {
            role for account in accounts for role in (account.user_roles or [])
        }
        names = role_names_for(sorted(role_ids))
        # Show all direct memberships, even when only one of them matched the filter.
        groups: Dict[str, List[int]] = {account.user_id: [] for account in accounts}
        if groups:
            query = memberships.where(TenantGroupUser.user_id.in_(list(groups))).order_by(TenantGroupUser.group_id)
            for user_id, group_id in session.execute(query).all():
                groups[user_id].append(group_id)
        # Member rows carry the same identity fields as the user list so the
        # drawer can show a username column next to the email.
        display_names = dict(
            session.execute(
                select(UserTenant.user_id, UserTenant.display_name).where(
                    UserTenant.tenant_id == tenant_id,
                    UserTenant.delete_flag == "N",
                    UserTenant.user_id.in_([account.user_id for account in accounts]),
                )
            ).all()
        ) if accounts else {}
        data = [
            {
                "user_id": account.user_id,
                "email": account.user_email,
                **({"display_name": display_names[account.user_id]}
                   if display_names.get(account.user_id) else {}),
                "group_ids": groups[account.user_id],
                "tenant_id": tenant_id,
                "roles": list(account.user_roles or []),
                "role_names": {code: names[code] for code in account.user_roles if code in names},
            }
            for account in accounts
        ]
        return {"users": data, "total": total}


def count_custom_roles_in_session(session, tenant_id: str) -> int:
    """Count live custom roles inside an open transaction."""
    return session.execute(
        select(func.count())
        .select_from(Role)
        .where(Role.tenant_id == tenant_id, Role.delete_flag == "N", Role.is_builtin.is_(False))
    ).scalar_one()


def custom_role_name_exists_in_session(
    session, tenant_id: str, role_name: str, exclude_role_id: str | None = None
) -> bool:
    """Uniqueness check inside an open transaction (caller holds the tenant lock)."""
    conditions = [
        Role.tenant_id == tenant_id,
        Role.delete_flag == "N",
        Role.role_name == role_name,
    ]
    if exclude_role_id:
        conditions.append(Role.role_id != exclude_role_id)
    return session.execute(select(func.count()).select_from(Role).where(*conditions)).scalar_one() > 0


def next_custom_role_id(session) -> str:
    number = session.execute(text("SELECT nextval('nexent.role_tenant_t_custom_role_id_seq')")).scalar_one()
    return f"R{number}"


def role_names_for(role_ids: List[str]) -> Dict[str, str]:
    """Return role id -> display name for the given role ids."""
    if not role_ids:
        return {}
    with get_db_session() as session:
        rows = session.execute(
            select(Role.role_id, Role.role_name).where(
                Role.role_id.in_(role_ids), Role.delete_flag == "N"
            )
        ).all()
        return {role_id: role_name for role_id, role_name in rows}


def role_options(tenant_id: str) -> List[Dict[str, Any]]:
    with get_db_session() as session:
        builtin = session.execute(
            select(Role).where(Role.role_id.in_(BUILTIN_ROLE_IDS), Role.delete_flag == "N")
        ).scalars().all()
        custom = session.execute(
            select(Role).where(
                Role.tenant_id == tenant_id,
                Role.delete_flag == "N",
                Role.is_builtin.is_(False),
            ).order_by(Role.role_name.asc())
        ).scalars().all()
        builtin_by_id = {role.role_id: role for role in builtin}
        ordered_builtin = [builtin_by_id[role_id] for role_id in BUILTIN_ROLE_IDS if role_id in builtin_by_id]
        return [
            {"role_id": role.role_id, "role_name": role.role_name, "is_builtin": bool(role.is_builtin)}
            for role in ordered_builtin + list(custom)
        ]


def tenant_role_exists(session, tenant_id: str, role_id: str) -> bool:
    """Whether the role is assignable in the tenant: an ordinary built-in or a
    live custom role owned by the tenant. Special identities (SU, ASSET_OWNER)
    are intentionally excluded; they keep their own provisioning rules."""
    if role_id in BUILTIN_ROLE_IDS:
        return True
    if not CUSTOM_ROLE_PATTERN.fullmatch(role_id):
        return False
    return session.scalar(
        select(Role.role_id).where(
            Role.role_id == role_id, Role.tenant_id == tenant_id,
            Role.is_builtin.is_(False), Role.delete_flag == "N",
        )
    ) is not None


def live_custom_roles(session, tenant_id: str) -> dict[str, str]:
    """Return active custom role IDs and names in the selected tenant."""
    rows = session.execute(
        select(Role.role_id, Role.role_name).where(
            Role.tenant_id == tenant_id, Role.is_builtin.is_(False), Role.delete_flag == "N",
        )
    )
    return {role_id: name for role_id, name in rows}
