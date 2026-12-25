# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Model grants for selection and management views."""

from sqlalchemy import select

from infrastructure.rdb.account_record import TenantGroupInfo
from infrastructure.rdb.client import get_db_session
from permission.authorization import grant_storage
from permission.authorization.full_scope import has_full_scope
from permission.authorization.grants import GrantAction, GrantScope, ResourceType, resolve_access


def selectable_models(records, user, tenant_id):
    """Filter selection results while leaving internal runtime lookup independent."""
    if not tenant_id or not user.user_id:
        return []
    if has_full_scope(user.effective_roles, ResourceType.MODEL, tenant_id=tenant_id):
        return records
    with get_db_session() as session:
        groups = grant_storage.groups_of_user(session, tenant_id=tenant_id, user_id=user.user_id)
        grants = grant_storage.list_for_resources(
            session, tenant_id=tenant_id, resource_type=ResourceType.MODEL,
            resource_ids=[str(record["model_id"]) for record in records],
        )
    return [
        record for record in records
        if record.get("created_by") == user.user_id or resolve_access(
            user_id=user.user_id, created_by=record.get("created_by"), has_full_scope=False,
            group_ids=groups, records=grants.get(str(record["model_id"]), ()),
        ) == GrantAction.USE
    ]


def attach_model_grant_scopes(records, tenant_id):
    """Attach the display scope for a page of models using batched reads."""
    if not records:
        return
    with get_db_session() as session:
        grants = grant_storage.list_for_resources(
            session, tenant_id=tenant_id, resource_type=ResourceType.MODEL,
            resource_ids=[str(record["model_id"]) for record in records],
        )
        group_ids = {grant.group_id for items in grants.values() for grant in items if grant.group_id is not None}
        names = {
            group_id: name for group_id, name in session.execute(
                select(TenantGroupInfo.group_id, TenantGroupInfo.group_name).where(
                    TenantGroupInfo.tenant_id == tenant_id, TenantGroupInfo.delete_flag == "N",
                    TenantGroupInfo.group_id.in_(group_ids),
                )
            )
        } if group_ids else {}
    for record in records:
        items = grants.get(str(record["model_id"]), ())
        record["grant_scope"] = "all" if any(grant.scope == GrantScope.ALL for grant in items) else "groups"
        record["grant_group_names"] = [names[grant.group_id] for grant in items if grant.group_id in names]
