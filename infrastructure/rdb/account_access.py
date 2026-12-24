# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant-scoped identity reads shared by service authorization."""

from typing import Dict, Iterable, List

from sqlalchemy import select

from contracts.access.roles import roles_from_record
from infrastructure.rdb.account_record import TenantGroupInfo, TenantGroupUser, UserOAuthAccount, UserTenant
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.orm import as_dict


def get_cas_identities(user_ids: Iterable[str]) -> Dict[str, Dict[str, str]]:
    """Return active CAS names and canonical emails in one bounded query."""
    ids = sorted({value for value in user_ids if isinstance(value, str) and value})
    if not ids:
        return {}
    statement = (
        select(UserOAuthAccount.user_id, UserOAuthAccount.provider_username, UserTenant.user_email)
        .join(UserTenant, UserTenant.user_id == UserOAuthAccount.user_id)
        .where(
            UserOAuthAccount.user_id.in_(ids),
            UserOAuthAccount.provider == "cas",
            UserOAuthAccount.delete_flag == "N",
            UserTenant.delete_flag == "N",
        )
        .order_by(UserOAuthAccount.oauth_account_id.asc())
    )
    with get_db_session() as session:
        rows = session.execute(statement).all()
        identities = {}
        for user_id, username, email in rows:
            name = (username or "").strip()
            if name and user_id not in identities:
                identities[user_id] = {"cas_username": name, "email": (email or "").strip()}
        return identities


def query_group_ids_by_user_in_tenant(user_id: str, tenant_id: str, *, session_factory=get_db_session) -> List[int]:
    """Return ``user_id``'s group IDs restricted to ``tenant_id``.

    Joins ``tenant_group_user_t`` with ``tenant_group_info_t`` so a user that
    happens to share a group ID across tenants cannot leak access. Filters on
    ``delete_flag='N'`` for both tables.
    """
    if not user_id or not tenant_id:
        return []
    with session_factory() as session:
        result = (
            session.query(TenantGroupUser.group_id)
            .join(
                TenantGroupInfo,
                TenantGroupInfo.group_id == TenantGroupUser.group_id,
            )
            .filter(
                TenantGroupUser.user_id == user_id,
                TenantGroupUser.delete_flag == "N",
                TenantGroupInfo.tenant_id == tenant_id,
                TenantGroupInfo.delete_flag == "N",
            )
            .all()
        )
    return [row[0] for row in result]


def filter_tenant_group_ids(group_ids: List[int], tenant_id: str, *, session_factory=get_db_session) -> List[int]:
    """Return the subset of ``group_ids`` that exist in ``tenant_id``.

    Used by the AIDP permission service to validate submitted ``group_ids``
    against the current tenant. Returns an empty list when no IDs match.
    """
    if not group_ids or not tenant_id:
        return []
    with session_factory() as session:
        rows = (
            session.query(TenantGroupInfo.group_id)
            .filter(
                TenantGroupInfo.group_id.in_(group_ids),
                TenantGroupInfo.tenant_id == tenant_id,
                TenantGroupInfo.delete_flag == "N",
            )
            .all()
        )
    return [row[0] for row in rows]


def get_user_role_by_tenant(user_id: str, tenant_id: str, *, session_factory=get_db_session) -> tuple[str, ...]:
    """Return the account roles within the given tenant.

    Joins ``user_tenant_t`` by ``(user_id, tenant_id)`` so the result is
    strictly tenant-scoped. Returns an empty tuple when no active row
    exists; callers should treat that as "no role".
    """
    if not user_id or not tenant_id:
        return ()
    with session_factory() as session:
        result = (
            session.query(UserTenant)
            .filter(
                UserTenant.user_id == user_id,
                UserTenant.tenant_id == tenant_id,
                UserTenant.delete_flag == "N",
            )
            .first()
        )
        # Access ORM attributes INSIDE the session context — the session
        # closes on context-manager exit and lazy-loaded attributes are not
        # reachable after that (would raise DetachedInstanceError).
        return roles_from_record(as_dict(result)) if result is not None else ()


def query_group_ids_by_user(user_id: str) -> List[int]:
    """Return every group ID the user belongs to, across tenants."""
    if not user_id:
        return []
    with get_db_session() as session:
        result = (
            session.query(TenantGroupUser.group_id)
            .filter(TenantGroupUser.user_id == user_id, TenantGroupUser.delete_flag == "N")
            .all()
        )
        return [record[0] for record in result]
