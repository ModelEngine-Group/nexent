# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant-scoped managed deletion with atomic account and relationship writes."""

import logging
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from contracts.constants.constants import ASSET_OWNER_ROLE, SU_ROLES, TENANT_ADMIN_ROLES
from contracts.constants.environment import ENABLE_AIDP_KNOWLEDGE
from contracts.errors.exceptions import ForbiddenError, RoleAssignmentConflict, UnauthorizedError
from permission.authorization.role_assignment import check_managed_target
from contracts.access.identity import MAX_BULK_USERS
from contracts.access.roles import has_any_role, roles_from_record
from infrastructure.rdb.client import db_client
from infrastructure.rdb.membership import active_admin_count, lock_tenants, locked_members
from management.db.identity.user_tenant import get_user_tenant_by_user_id
from management.db.knowledge_base.personal_cleanup import list_personal_knowledge_bases
from management.services.knowledge_base.deprovision import execute_cleanup, prepare_private_cleanup
from management.services.identity.users import delete_managed_user_records

logger = logging.getLogger(__name__)


class BulkUserOperationBusy(RoleAssignmentConflict):
    """The selected tenant already has an import or managed deletion."""


class UserDeletionRejected(RoleAssignmentConflict):
    def __init__(self, users: list[dict]):
        super().__init__("The selected users cannot all be deleted")
        self.users = users


@contextmanager
def bulk_user_operation(tenant_id: str):
    """Hold the shared, nonblocking tenant lock through commit and cleanup."""
    key = {"key": f"tenant-bulk-user-operation:{tenant_id}"}
    with db_client.engine.connect() as connection:
        acquired = connection.scalar(text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))"), key)
        if not acquired:
            raise BulkUserOperationBusy("Another user import or deletion is running for this tenant")
        try:
            connection.commit()
            yield connection
        finally:
            try:
                connection.rollback()
                connection.execute(text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), key)
                connection.commit()
            except Exception:
                connection.invalidate()
                logger.warning("Failed to release the bulk user operation lock cleanly", exc_info=True)


def check_managed_user_scope(actor, tenant_id):
    roles = roles_from_record(actor)
    if not has_any_role(roles, SU_ROLES) and not (
        has_any_role(roles, TENANT_ADMIN_ROLES) and actor["tenant_id"] == tenant_id
    ):
        raise ForbiddenError("Not authorized to manage users in this tenant")


def _selected_ids(user_ids):
    if not 1 <= len(user_ids) <= MAX_BULK_USERS:
        raise ValueError("Select between 1 and 500 users")
    return list(dict.fromkeys(user_ids))


def _blocked_targets(actor_id, tenant_id, user_ids, members, roles_by_user):
    rejected = []
    for user_id in user_ids:
        member = members.get(user_id)
        if user_id == actor_id:
            reason = "current_account"
        elif not member:
            reason = "user_not_found"
        elif member["tenant_id"] != tenant_id:
            reason = "outside_tenant"
        elif has_any_role(roles_by_user[user_id], SU_ROLES):
            reason = "super_admin"
        elif has_any_role(roles_by_user[user_id], {ASSET_OWNER_ROLE}):
            reason = "asset_owner"
        else:
            continue
        rejected.append({
            "user_id": user_id,
            "email": member.get("user_email") if member and member["tenant_id"] == tenant_id else None,
            "reason": reason,
        })
    return rejected


def _delete_records(connection, actor_id, tenant_id, user_ids, *, validate_only=False):
    with Session(connection) as db, db.begin():
        lock_tenants(db, [tenant_id])
        members = locked_members(db, [actor_id, *user_ids])
        check_managed_user_scope(members.get(actor_id), tenant_id)
        roles_by_user = {
            user_id: roles_from_record(members[user_id])
            for user_id in user_ids
            if user_id in members and members[user_id]["tenant_id"] == tenant_id
        }
        rejected = _blocked_targets(actor_id, tenant_id, user_ids, members, roles_by_user)
        if rejected:
            raise UserDeletionRejected(rejected)
        selected_admins = sum(
            has_any_role(roles, TENANT_ADMIN_ROLES) for roles in roles_by_user.values()
        )
        if active_admin_count(db, tenant_id) <= selected_admins:
            raise RoleAssignmentConflict("Cannot remove the last active tenant administrator")
        if validate_only:
            return
        for user_id in user_ids:
            delete_managed_user_records(user_id, actor_id, db)


def _load_personal_kbs(tenant_id, user_ids, *, preview=False):
    try:
        rows = list_personal_knowledge_bases(tenant_id, user_ids, use_aidp=ENABLE_AIDP_KNOWLEDGE)
        if ENABLE_AIDP_KNOWLEDGE and preview and rows:
            from management.services.knowledge_base.providers.shared_aidp import list_existing_aidp_kb_names

            names = list_existing_aidp_kb_names()
            return [
                {**row, "name": names[row["resource_id"]] or row.get("name")}
                for row in rows if row["resource_id"] in names
            ]
        return rows
    except Exception:
        logger.warning("Could not identify personal knowledge bases for tenant %s", tenant_id, exc_info=True)
        return None


def preview_managed_deletion(actor_id: str, tenant_id: str, user_ids: list[str]) -> dict:
    user_ids = _selected_ids(user_ids)
    check_managed_user_scope(get_user_tenant_by_user_id(actor_id), tenant_id)
    rows = _load_personal_kbs(tenant_id, user_ids, preview=True)
    by_owner: dict[str, list[dict[str, str]]] = {}
    for row in rows or ():
        resource_id = row["resource_id"]
        by_owner.setdefault(row["owner_id"], []).append({
            "id": resource_id,
            "name": row.get("name") or resource_id,
        })
    return {
        "user_count": len(user_ids),
        "personal_kb_owner_count": len(by_owner) if rows is not None else None,
        "personal_kb_count": len(rows) if rows is not None else None,
        "personal_knowledge_bases": [
            {"owner_id": owner_id, "knowledge_bases": by_owner[owner_id]}
            for owner_id in user_ids if owner_id in by_owner
        ] if rows is not None else None,
    }


async def _cleanup_personal_kbs(tenant_id, user_ids):
    rows = await run_in_threadpool(_load_personal_kbs, tenant_id, user_ids)
    for row in rows or ():
        resource_id = row["resource_id"]
        try:
            if row["resource_type"] == "aidp_kb":
                from management.services.knowledge_base.providers.shared_aidp import delete_personal_aidp_kb

                deleted = await run_in_threadpool(delete_personal_aidp_kb, tenant_id, resource_id, row["owner_id"])
                if not deleted:
                    logger.warning("AIDP did not delete personal knowledge base %s", resource_id)
        except Exception:
            logger.warning("Failed to delete personal knowledge base %s", resource_id, exc_info=True)


async def _execute_plans(plans):
    for plan in plans:
        try:
            await execute_cleanup(plan)
        except Exception:
            logger.exception("Private knowledge cleanup failed after account deletion")


async def delete_managed_users(actor_id: str, tenant_id: str, user_ids: list[str]) -> int:
    user_ids = _selected_ids(user_ids)
    actor = await run_in_threadpool(get_user_tenant_by_user_id, actor_id)
    check_managed_user_scope(actor, tenant_id)
    with bulk_user_operation(tenant_id) as connection:
        plans = []
        if not ENABLE_AIDP_KNOWLEDGE:
            await run_in_threadpool(_delete_records, connection, actor_id, tenant_id, user_ids, validate_only=True)
            # A PRIVATE visibility flag can coexist with an active resource grant.
            # Re-read the preview policy before admission and fail closed on lookup errors.
            rows = await run_in_threadpool(_load_personal_kbs, tenant_id, user_ids)
            eligible = {user_id: set() for user_id in user_ids}
            for row in rows or ():
                eligible[row["owner_id"]].add(row["resource_id"])
            plans = [
                await prepare_private_cleanup(user_id, tenant_id, actor_id, eligible_indexes=allowed)
                for user_id, allowed in eligible.items() if allowed
            ]
        await run_in_threadpool(_delete_records, connection, actor_id, tenant_id, user_ids)
        if ENABLE_AIDP_KNOWLEDGE:
            await _cleanup_personal_kbs(tenant_id, user_ids)
        await _execute_plans(plans)
    return len(user_ids)


async def delete_managed_user(user_id: str, current_user_id: str) -> str:
    # Get user tenant ID for cleanup operations
    user_tenant = get_user_tenant_by_user_id(user_id)
    if not user_tenant:
        raise ValueError(f"User {user_id} not found")

    tenant_id = user_tenant["tenant_id"]

    actor = get_user_tenant_by_user_id(current_user_id)
    if not actor:
        raise UnauthorizedError("User not found")
    # Preserve tenant-admin denials. The locked deletion check also covers platform admins.
    if not has_any_role(roles_from_record(actor), SU_ROLES):
        check_managed_target(actor, user_tenant)
    if current_user_id == user_id:
        raise UserDeletionRejected([{
            "user_id": user_id, "email": user_tenant.get("user_email"), "reason": "current_account",
        }])

    await delete_managed_users(current_user_id, tenant_id, [user_id])
    return tenant_id
