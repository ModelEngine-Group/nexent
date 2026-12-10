# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Knowledge-base permission resolution and reusable permission requirements."""

import logging
from typing import List, Optional

from sqlalchemy import select

from contracts.constants.constants import ASSET_OWNER_TENANT_ID, PERMISSION_EDIT
from contracts.constants.environment import IS_SPEED_MODE
from infrastructure.rdb.account_access import query_group_ids_by_user_in_tenant
from infrastructure.rdb.account_record import TenantGroupInfo
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.knowledge_search_records import attach_knowledge_grants
from management.db.identity.user_tenant import get_user_tenant_by_user_id
from management.db.knowledge_base.repository import get_knowledge_metadata_by_index_names, get_knowledge_record
from management.services.permission.identity.group_tree import path_ids
from permissions.dac import ResourceAccessControl as ResourceAccessControl, resolve_knowledge_permissions
from permissions.grants import GrantAction, ResourceType

logger = logging.getLogger("knowledge_base_permission_service")

CREATOR_PERMISSION = "CREATOR"


def resolve_knowledge_base_permission(
    index_name: str,
    user_id: str,
    tenant_id: Optional[str] = None,
    *,
    write_permission: str = "kb:update",
) -> Optional[str]:
    """Resolve the current user's permission for one knowledge base."""
    record = get_knowledge_record({"index_name": index_name})
    if not record:
        raise ValueError(f"Knowledge base '{index_name}' not found")

    return resolve_knowledge_base_permissions(
        [dict(record, index_name=index_name)], user_id, tenant_id, write_permission=write_permission,
    )[index_name]


def resolve_knowledge_base_permissions(
    records: List[dict], user_id: str, tenant_id: Optional[str] = None, *, write_permission: str = "kb:update",
) -> dict[str, Optional[str]]:
    """Resolve a page with one role lookup and one group lookup."""
    if not records:
        return {}
    user_tenant = get_user_tenant_by_user_id(user_id)
    actor_tenant = str((user_tenant or {}).get("tenant_id") or tenant_id or "")
    groups = query_group_ids_by_user_in_tenant(user_id, actor_tenant) if user_tenant or IS_SPEED_MODE else []
    attach_knowledge_grants([record for record in records if "knowledge_grants" not in record])
    return resolve_knowledge_permissions(
        records, user_id, tenant_id, user_tenant, groups,
        speed_mode=IS_SPEED_MODE, asset_owner_tenant_id=ASSET_OWNER_TENANT_ID, write_permission=write_permission,
    )



def require_knowledge_base_permission(
    index_name: str,
    user_id: str,
    tenant_id: Optional[str],
    *,
    accepted_permissions: Optional[set[str]],
    error_message: str,
    write_permission: str = "kb:update",
) -> str:
    """Resolve one permission and enforce the accepted permission set."""
    permission = resolve_knowledge_base_permission(index_name, user_id, tenant_id, write_permission=write_permission)
    if permission is None or (
        accepted_permissions is not None and permission not in accepted_permissions
    ):
        raise PermissionError(error_message)
    return permission


def require_knowledge_base_edit_permission(
    index_name: str,
    user_id: str,
    tenant_id: Optional[str] = None,
) -> str:
    return require_knowledge_base_permission(
        index_name,
        user_id,
        tenant_id,
        accepted_permissions={PERMISSION_EDIT, CREATOR_PERMISSION},
        error_message="No permission to modify this knowledge base",
    )


def require_knowledge_base_read_permission(
    index_name: str,
    user_id: str,
    tenant_id: Optional[str] = None,
) -> str:
    return require_knowledge_base_permission(
        index_name,
        user_id,
        tenant_id,
        accepted_permissions=None,
        error_message="No permission to access this knowledge base",
    )


def list_knowledge_grants(index_name, user_id, tenant_id, *, page=None, page_size=None):
    record = get_knowledge_record({"index_name": index_name})
    if not record:
        raise ValueError(f"Knowledge base '{index_name}' not found")
    if resolve_knowledge_base_permissions([record], user_id, tenant_id).get(index_name) is None:
        raise PermissionError("No permission to access this knowledge base")
    grants = record.get("knowledge_grants", [])
    group_ids = [grant.group_id for grant in grants]

    groups = {}
    group_names = {}
    if group_ids:
        with get_db_session() as session:
            active_groups = select(TenantGroupInfo.group_id, TenantGroupInfo.group_name).where(
                TenantGroupInfo.tenant_id == record["tenant_id"], TenantGroupInfo.delete_flag == "N",
            )
            groups = {
                group_id: (name, path_ids(path))
                for group_id, name, path in session.execute(
                    active_groups.add_columns(TenantGroupInfo.group_path).where(TenantGroupInfo.group_id.in_(group_ids))
                )
            }
            group_names = {group_id: name for group_id, (name, _) in groups.items()}
            ancestor_ids = {node for _, path in groups.values() for node in path} - group_names.keys()
            if ancestor_ids:
                group_names.update(
                    (group_id, name) for group_id, name in session.execute(
                        active_groups.where(TenantGroupInfo.group_id.in_(ancestor_ids))
                    )
                )
    items = [
        {
            "group_id": grant.group_id,
            "group_name": groups[grant.group_id][0],
            "group_path": " / ".join(group_names[node] for node in groups[grant.group_id][1] if node in group_names)
            or groups[grant.group_id][0],
            "action": grant.action,
        }
        for grant in grants if grant.group_id in groups
    ]
    result = {
        "resource_type": ResourceType.KB, "resource_id": index_name, "scope": "groups", "total": len(items),
        "total_edit": sum(item["action"] == GrantAction.EDIT for item in items),
        "total_view": sum(item["action"] == GrantAction.VIEW for item in items),
        "items": items,
    }
    if page is not None and page_size is not None:
        start = (page - 1) * page_size
        result.update(page=page, page_size=page_size, total_pages=(len(items) + page_size - 1) // page_size)
        result["items"] = items[start:start + page_size]
    return result


def filter_accessible_indices(
    index_names: List[str],
    user_id: str,
    tenant_id: Optional[str] = None,
) -> List[str]:
    """Return the input-order subset for which the user has read access."""
    try:
        records = get_knowledge_metadata_by_index_names(index_names)
        permissions = resolve_knowledge_base_permissions(records, user_id, tenant_id)
    except Exception:
        logger.exception("Unable to authorize knowledge search scope")
        return []
    return [index_name for index_name in index_names if permissions.get(index_name) is not None]
