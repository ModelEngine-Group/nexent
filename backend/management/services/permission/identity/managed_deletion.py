# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant-scoped managed deletion with atomic account and relationship writes."""

import logging
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from contracts.constants.constants import ASSET_OWNER_ROLE, SU_ROLES, TENANT_ADMIN_ROLES
from contracts.constants.environment import ENABLE_AIDP_KNOWLEDGE
from contracts.errors.exceptions import ForbiddenError, RoleAssignmentConflict
from contracts.identity import MAX_BULK_USERS
from contracts.roles import has_any_role, roles_from_record
from infrastructure.rdb.client import db_client
from management.db.identity.membership import active_admin_count, lock_tenants, locked_members
from management.db.identity.user_tenant import get_user_tenant_by_user_id
from management.db.knowledge_base.personal_cleanup import list_personal_knowledge_bases
from management.services.knowledge_base.common import get_vector_db_core
from management.services.knowledge_base.management import KnowledgeBaseManagementService
from management.services.permission.identity.users import delete_managed_user_records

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


def _delete_records(connection, actor_id, tenant_id, user_ids):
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
            else:
                await KnowledgeBaseManagementService.full_delete_knowledge_base(
                    resource_id, get_vector_db_core(), row["owner_id"], keep_agent_references=True,
                )
        except Exception:
            logger.warning("Failed to delete personal knowledge base %s", resource_id, exc_info=True)


async def delete_managed_users(actor_id: str, tenant_id: str, user_ids: list[str]) -> int:
    user_ids = _selected_ids(user_ids)
    actor = await run_in_threadpool(get_user_tenant_by_user_id, actor_id)
    check_managed_user_scope(actor, tenant_id)
    with bulk_user_operation(tenant_id) as connection:
        await run_in_threadpool(_delete_records, connection, actor_id, tenant_id, user_ids)
        await _cleanup_personal_kbs(tenant_id, user_ids)
    return len(user_ids)
