# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Group service for managing groups and group memberships.
"""

import logging
from typing import Any, Dict, List, Optional, Union

from contracts.constants.constants import DEFAULT_GROUP_ID
from contracts.errors.exceptions import (
    ForbiddenError,
    NotFoundException,
    TenantResourceLimitError,
    UnauthorizedError,
    ValidationError,
)
from contracts.access.roles import GROUP_MANAGE_ROLES, has_any_role, roles_from_record
from infrastructure.rdb.client import get_db_session
from management.db.configuration.tenant import (
    get_single_config_info,
    insert_config,
    update_config_by_tenant_config_id,
)
from management.db.identity.group import (
    add_group,
    add_user_to_group,
    check_user_in_group,
    count_subtree_users_by_tenant,
    count_users_by_group_ids,
    modify_group,
    move_group_subtree,
    preview_group_subtree_deletion,
    query_group_ids_by_user,
    query_group_tree,
    query_group_users,
    query_groups,
    query_groups_by_tenant,
    remove_empty_group,
    remove_group_subtrees,
    remove_user_from_group,
    remove_users_from_group,
    replace_group_members,
)
from infrastructure.rdb.membership import get_user_tenant_by_user_id
from management.db.identity.user_tenant import get_user_tenant_in_tenant
from management.services.identity import tenants as tenant_service
from management.services.identity.display import enrich_cas_usernames
from management.services.identity.display import enrich_role_names
from permission.authorization.roles import is_super_admin, is_tenant_admin

logger = logging.getLogger(__name__)


def _is_platform_admin(user_info: Dict[str, Any]) -> bool:
    """SU is the platform administrator and may manage the groups of any tenant."""
    return is_super_admin(roles_from_record(user_info))


def _require_group_in_tenant(
    group: Dict[str, Any], user_info: Dict[str, Any], *, kind: str = "Group"
) -> None:
    """Reject a foreign group as not found, so its existence is not revealed and no 401 is sent."""
    if _is_platform_admin(user_info):
        return
    if str(group.get("tenant_id")) != str(user_info.get("tenant_id")):
        raise NotFoundException(f"{kind} {group.get('group_id')} not found")


def _require_caller_tenant(tenant_id: str, user_info: Dict[str, Any]) -> None:
    """Reject a foreign tenant before any parent or member lookup can confirm a foreign row exists."""
    if _is_platform_admin(user_info):
        return
    if not user_info.get("tenant_id") or str(tenant_id) != str(user_info.get("tenant_id")):
        raise NotFoundException(f"Tenant {tenant_id} not found")


def _require_members_in_tenant(user_ids: List[str], tenant_id: str) -> None:
    """Require every requested member to hold an active relationship with the group's tenant.

    An unknown ID is refused the same way as a foreign one, so a membership row can
    never outlive its user or cross a tenant boundary.
    """
    for member_id in dict.fromkeys(user_ids):
        if not get_user_tenant_in_tenant(member_id, tenant_id):
            raise ValidationError(f"User {member_id} does not belong to tenant {tenant_id}")


def _require_group_management_role(user_info: Dict[str, Any]) -> None:
    """Membership writes are administrative; a plain member role may not perform them."""
    user_role = roles_from_record(user_info)
    if not has_any_role(user_role, GROUP_MANAGE_ROLES):
        raise UnauthorizedError(f"User role {user_role} not authorized to manage group memberships")


def _require_groups_in_tenant(group_ids: List[int], user_info: Dict[str, Any]) -> None:
    """Require every requested group to exist in the caller's tenant before anything is written."""
    if _is_platform_admin(user_info):
        return
    rows_by_id = {row.get("group_id"): row for row in query_groups(list(group_ids))}
    for group_id in group_ids:
        group = rows_by_id.get(group_id)
        if group is None:
            raise NotFoundException(f"Group {group_id} not found")
        _require_group_in_tenant(group, user_info)


def _raise_delete_rejection(group_id: int, child_count: int, member_count: int) -> None:
    """Raise the structured rejection reporting both blockers in one payload.

    reason keeps the historical primary-blocker rule (HAS_CHILDREN wins) so
    older clients keep working; child_count, member_count and member_names
    carry the full picture for clients that read them.
    """
    member_names: List[str] = []
    if member_count > 0:
        members = get_group_users(group_id)
        member_names = [member.get("username") or member.get("id") for member in members[:5]]
    if child_count > 0:
        message = "Delete or move child groups first"
        if member_count > 0:
            message = (
                f"Group still has {child_count} child groups and {member_count} members: "
                f"{', '.join(member_names)}. Delete or move the child groups and remove the members first"
            )
        payload: Dict[str, Any] = {
            "reason": "HAS_CHILDREN",
            "child_count": child_count,
            "member_count": member_count,
            "member_names": member_names,
            "message": message,
        }
    else:
        message = f"Group still has {member_count} members: {', '.join(member_names)}. Remove them first"
        payload = {
            "reason": "HAS_MEMBERS",
            "child_count": 0,
            "member_count": member_count,
            "member_names": member_names,
            "message": message,
        }
    error = ValidationError(message)
    error.payload = payload
    raise error


def get_group_info(group_id: Union[int, str, List[int]]) -> Union[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Get group(s) by group ID(s).

    Args:
        group_id: Group ID(s) - can be int, comma-separated string, or list of ints

    Returns:
        Single group dict with group_id, group_name, group_description if int provided,
        list of group dicts if string/list provided

    Raises:
        NotFoundException: When group not found
    """
    result = query_groups(group_id)

    if isinstance(group_id, int) and result is None:
        raise NotFoundException(f"Group {group_id} not found")

    # Extract only the required fields: group_id, group_name, group_description
    if isinstance(group_id, int) and result is not None:
        # Single group result
        return {
            "group_id": result.get("group_id"),
            "group_name": result.get("group_name"),
            "group_description": result.get("group_description")
        }
    elif isinstance(group_id, (str, list)) and result is not None:
        # List of groups result
        filtered_groups = []
        for group in result:
            filtered_groups.append({
                "group_id": group.get("group_id"),
                "group_name": group.get("group_name"),
                "group_description": group.get("group_description")
            })
        return filtered_groups

    return result


def get_groups_by_tenant(tenant_id: str, page: Optional[int] = 1, page_size: Optional[int] = 20,
                         sort_by: str = "created_at", sort_order: str = "desc",
                         search: Optional[str] = None) -> Dict[str, Any]:
    """
    Get groups for a specific tenant with pagination and sorting.

    Args:
        tenant_id (str): Tenant ID
        page (Optional[int]): Page number (1-based). If None, returns all data
        page_size (Optional[int]): Number of items per page. If None, returns all data
        sort_by (str): Field to sort by
        sort_order (str): Sort order (asc or desc)

    Returns:
        Dict[str, Any]: Dictionary containing groups list and total count
    """
    # Get paginated results and total count
    if search:
        result = query_groups_by_tenant(tenant_id, page, page_size, sort_by, sort_order, search)
    else:
        result = query_groups_by_tenant(tenant_id, page, page_size, sort_by, sort_order)

    # Filter to only return required fields for each group and add user count
    group_ids = [group["group_id"] for group in result["groups"] if group.get("group_id")]
    counts = count_users_by_group_ids(group_ids) if group_ids else {}
    filtered_groups = []
    for group in result["groups"]:
        group_id = group.get("group_id")
        user_count = counts.get(group_id, 0)
        filtered_groups.append({
            "group_id": group.get("group_id"),
            "group_name": group.get("group_name"),
            "group_description": group.get("group_description"),
            "parent_group_id": group.get("parent_group_id"),
            "group_path": group.get("group_path"),
            "user_count": user_count
        })

    return {
        "groups": filtered_groups,
        "total": result["total"]
    }


def get_group_tree(tenant_id: str) -> List[Dict[str, Any]]:
    """Flat group rows ordered by creation time, with parent, path and member counts.

    user_count is the direct member count; subtree_user_count is the distinct
    member count of the group and all its descendants, matching the member
    table's subtree scope. Both are computed with one batch query each.
    """
    rows = query_group_tree(tenant_id)
    group_ids = [row["group_id"] for row in rows if row.get("group_id")]
    counts = count_users_by_group_ids(group_ids) if group_ids else {}
    subtree_counts = count_subtree_users_by_tenant(tenant_id) if group_ids else {}
    return [
        {
            "group_id": row.get("group_id"),
            "group_name": row.get("group_name"),
            "group_description": row.get("group_description"),
            "parent_group_id": row.get("parent_group_id"),
            "group_path": row.get("group_path"),
            "user_count": counts.get(row.get("group_id"), 0),
            "subtree_user_count": subtree_counts.get(row.get("group_id"), 0),
        }
        for row in rows
    ]


def get_tenant_default_group_id(tenant_id: str) -> Optional[int]:
    """
    Get the default group ID for a tenant.

    Args:
        tenant_id (str): Tenant ID

    Returns:
        Optional[int]: Default group ID if exists, None otherwise
    """
    try:
        tenant_info = tenant_service.get_tenant_info(tenant_id)
        default_group_id = tenant_info.get("default_group_id")
        return int(default_group_id) if default_group_id else None
    except Exception as e:
        logger.warning(f"Failed to get default group ID for tenant {tenant_id}: {str(e)}")
        return None


def set_tenant_default_group_id(tenant_id: str, group_id: int, updated_by: Optional[str] = None) -> bool:
    """
    Set the default group ID for a tenant.

    Args:
        tenant_id (str): Tenant ID
        group_id (int): Group ID to set as default
        updated_by (Optional[str]): User ID performing the update

    Returns:
        bool: Whether the operation was successful

    Raises:
        NotFoundException: When tenant or group not found
        ValidationError: When group doesn't belong to the tenant
    """
    # Verify tenant exists
    try:
        tenant_info = tenant_service.get_tenant_info(tenant_id)
        if not tenant_info:
            raise NotFoundException(f"Tenant {tenant_id} not found")
    except NotFoundException:
        raise

    # Verify group exists and belongs to the tenant
    group = query_groups(group_id)
    if not group:
        raise NotFoundException(f"Group {group_id} not found")

    # Check if group belongs to the tenant (groups are tenant-specific)
    if str(group.get("tenant_id")) != tenant_id:
        raise ValidationError(
            f"Group {group_id} does not belong to tenant {tenant_id}")

    try:
        # Try to update existing default group config
        existing_config = get_single_config_info(tenant_id, DEFAULT_GROUP_ID)
        if existing_config:
            success = update_config_by_tenant_config_id(
                existing_config["tenant_config_id"],
                str(group_id)
            )
            if success:
                logger.info(
                    f"Updated default group ID to {group_id} for tenant {tenant_id} by user {updated_by}")
        else:
            # Create new default group config
            config_data = {
                "tenant_id": tenant_id,
                "config_key": DEFAULT_GROUP_ID,
                "config_value": str(group_id),
                "created_by": updated_by,
                "updated_by": updated_by
            }
            success = insert_config(config_data)
            if success:
                logger.info(
                    f"Set default group ID to {group_id} for tenant {tenant_id} by user {updated_by}")

        return success

    except Exception as e:
        logger.error(
            f"Failed to set default group ID to {group_id} for tenant {tenant_id}: {str(e)}")
        raise ValidationError(f"Failed to set default group: {str(e)}")


def create_group(tenant_id: str, group_name: str, group_description: Optional[str] = None,
               user_id: str = None, parent_group_id: Optional[int] = None,
               user_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    """Create a group and bind initial members in one transaction; any failure rolls back the creation.

    ADMIN may only create in their own tenant; SU in any tenant.
    """
    # Check user permission
    if user_id:
        user_info = get_user_tenant_by_user_id(user_id)
        if not user_info:
            raise NotFoundException(f"User {user_id} not found")

        user_role = roles_from_record(user_info)
        if not is_tenant_admin(user_role):
            raise ForbiddenError(f"User role {user_role} not authorized to create groups")

        # The requested tenant is fixed to the caller's before the members
        # and the parent are examined.
        _require_caller_tenant(tenant_id, user_info)

    # Validate initial members before opening the write transaction so an
    # invalid member list never creates a group.
    for member_id in user_ids or []:
        if not get_user_tenant_in_tenant(member_id, tenant_id):
            raise ValidationError(f"User {member_id} does not belong to tenant {tenant_id}")

    # Create the group and bind initial members in one caller-owned transaction.
    with get_db_session() as session:
        group_id = add_group(
            tenant_id=tenant_id,
            group_name=group_name,
            group_description=group_description,
            created_by=user_id,
            parent_group_id=parent_group_id,
            db_session=session,
        )
        for member_id in user_ids or []:
            add_user_to_group(
                group_id=group_id,
                user_id=member_id,
                created_by=user_id,
                db_session=session,
            )

    created = query_groups(group_id) or {}
    logger.info(f"Created group {group_name} for tenant {tenant_id} by user {user_id}")

    return {
        "group_id": group_id,
        "group_name": group_name,
        "group_description": group_description,
        "parent_group_id": created.get("parent_group_id"),
        "group_path": created.get("group_path"),
    }


def update_group(group_id: int, updates: Dict[str, Any], user_id: str) -> bool:
    """Update group information after permission and tenant checks."""
    # Check user permission
    user_info = get_user_tenant_by_user_id(user_id)
    if not user_info:
        raise NotFoundException(f"User {user_id} not found")

    user_role = roles_from_record(user_info)
    if not is_tenant_admin(user_role):
        raise UnauthorizedError(f"User role {user_role} not authorized to update groups")

    # Check if group exists
    group = query_groups(group_id)
    if not group:
        raise NotFoundException(f"Group {group_id} not found")
    _require_group_in_tenant(group, user_info)

    # modify_group checks sibling name uniqueness inside the tenant lock.
    success = modify_group(
        group_id=group_id,
        updates=updates,
        updated_by=user_id
    )

    if success:
        logger.info(f"Updated group {group_id} by user {user_id}")

    return success


def delete_group(group_id: int, user_id: str) -> bool:
    """Delete a group with no active children or members; rejections carry a machine-readable payload."""
    # Check user permission
    user_info = get_user_tenant_by_user_id(user_id)
    if not user_info:
        raise NotFoundException(f"User {user_id} not found")

    user_role = roles_from_record(user_info)
    if not is_tenant_admin(user_role):
        raise UnauthorizedError(f"User role {user_role} not authorized to delete groups")

    # Check if group exists
    group = query_groups(group_id)
    if not group:
        raise NotFoundException(f"Group {group_id} not found")
    _require_group_in_tenant(group, user_info)

    outcome = remove_empty_group(group_id=group_id, updated_by=user_id)
    if not outcome["deleted"]:
        _raise_delete_rejection(group_id, outcome["child_count"], outcome["member_count"])

    logger.info(f"Deleted group {group_id} by user {user_id}")

    return True


def move_group(group_id: int, new_parent_id: Optional[int], user_id: str) -> Dict[str, Any]:
    """Move a group under a new parent (None = top level); memberships and grants are never touched."""
    # Check user permission
    user_info = get_user_tenant_by_user_id(user_id)
    if not user_info:
        raise NotFoundException(f"User {user_id} not found")

    user_role = roles_from_record(user_info)
    if not is_tenant_admin(user_role):
        raise UnauthorizedError(f"User role {user_role} not authorized to move groups")

    # ADMIN may only move within their own tenant; the parent is checked by move_group_subtree.
    group = query_groups(group_id)
    if not group:
        raise NotFoundException(f"Group {group_id} not found")
    _require_group_in_tenant(group, user_info)

    updated_count = move_group_subtree(group_id=group_id, new_parent_id=new_parent_id, updated_by=user_id)
    group = query_groups(group_id) or {}

    logger.info(f"Moved group {group_id} under parent {new_parent_id} by user {user_id}")

    return {
        "group_id": group_id,
        "parent_group_id": new_parent_id,
        "group_path": group.get("group_path"),
        "updated_count": updated_count,
    }


def batch_delete_groups(
    group_ids: List[int],
    user_id: str,
    expected_group_ids: Optional[List[int]] = None,
    expected_member_binding_count: Optional[int] = None,
) -> Dict[str, Any]:
    """Cascade delete of the requested roots and their active subtrees in one transaction.

    When the caller passes the scope it confirmed (expected_group_ids and/or
    expected_member_binding_count), the database layer re-validates it under the
    tenant lock and refuses a changed scope with a structured SCOPE_CHANGED
    rejection; passing neither keeps the historical unconditional behaviour.
    """
    if not group_ids:
        raise ValidationError("group_ids is required for batch deletion")

    # Check user permission
    user_info = get_user_tenant_by_user_id(user_id)
    if not user_info:
        raise NotFoundException(f"User {user_id} not found")

    user_role = roles_from_record(user_info)
    if not is_tenant_admin(user_role):
        raise UnauthorizedError(f"User role {user_role} not authorized to delete groups")

    # A tenant administrator may only delete groups of their own tenant. The
    # check precedes the cascade, which looks groups up by ID alone.
    _require_groups_in_tenant(group_ids, user_info)

    result = remove_group_subtrees(
        group_ids=group_ids,
        updated_by=user_id,
        expected_group_ids=expected_group_ids,
        expected_member_binding_count=expected_member_binding_count,
    )

    logger.info(
        f"Batch deleted {result['deleted_count']} groups "
        f"(requested {len(group_ids)}, unbound {result['unbound_member_count']} memberships) by user {user_id}"
    )

    return {**result, "requested_count": len(group_ids)}


def preview_groups_deletion(group_ids: List[int], user_id: str) -> Dict[str, Any]:
    """Authoritative read-only impact of a cascade delete of the requested roots.

    Authorization is the batch delete's: a group manager of the groups' tenant
    (SU anywhere). Nothing is locked or written; the counts describe what
    remove_group_subtrees would remove at read time, so a confirmation dialog
    never has to estimate the subtree from a possibly stale local tree.
    """
    if not group_ids:
        raise ValidationError("group_ids is required for deletion preview")

    # Check user permission exactly like batch_delete_groups.
    user_info = get_user_tenant_by_user_id(user_id)
    if not user_info:
        raise NotFoundException(f"User {user_id} not found")

    user_role = roles_from_record(user_info)
    if not has_any_role(user_role, GROUP_MANAGE_ROLES):
        raise UnauthorizedError(f"User role {user_role} not authorized to preview group deletion")

    # A tenant administrator may only preview groups of their own tenant; a
    # foreign group is refused as not found before any subtree is read.
    _require_groups_in_tenant(group_ids, user_info)

    preview = preview_group_subtree_deletion(group_ids=group_ids)
    # Display names follow get_group_users: the account email, overridden by
    # the CAS username when one is known, falling back to the user ID.
    sample = preview.pop("member_sample")
    enrich_cas_usernames(sample, {"cas_username": "user_id"})
    preview["member_names"] = [
        row.get("cas_username") or row.get("username") or row.get("user_id") for row in sample
    ]
    return preview


def batch_move_groups(group_ids: List[int], new_parent_id: Optional[int], user_id: str) -> Dict[str, Any]:
    """Move groups one at a time, reporting per-group failures; redundant descendant roots are dropped.

    Unexpected errors propagate instead of being recorded as one group's rejection.
    """
    if not group_ids:
        raise ValidationError("group_ids is required for batch moving")

    # Check user permission
    user_info = get_user_tenant_by_user_id(user_id)
    if not user_info:
        raise NotFoundException(f"User {user_id} not found")

    user_role = roles_from_record(user_info)
    if not is_tenant_admin(user_role):
        raise UnauthorizedError(f"User role {user_role} not authorized to move groups")

    # Check the parent's tenant up front so a foreign parent fails before any group moves.
    _require_groups_in_tenant(group_ids, user_info)
    if new_parent_id is not None and not _is_platform_admin(user_info):
        parent = query_groups(new_parent_id)
        if not parent:
            raise NotFoundException(f"Parent group {new_parent_id} not found")
        _require_group_in_tenant(parent, user_info, kind="Parent group")

    requested = query_groups(list(dict.fromkeys(group_ids)))
    requested_rows = requested if isinstance(requested, list) else []
    roots = _topmost_groups(requested_rows)

    moved: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    for group in roots:
        group_id = group["group_id"]
        try:
            updated_count = move_group_subtree(group_id=group_id, new_parent_id=new_parent_id, updated_by=user_id)
            moved.append({"group_id": group_id, "updated_count": updated_count})
        except (NotFoundException, ValidationError) as exc:
            # Only a rejected group is a per-group failure; other errors propagate to the API layer.
            logger.warning(f"Batch move skipped group {group_id}: {str(exc)}")
            failed.append({"group_id": group_id, "reason": str(exc)})

    logger.info(
        f"Batch moved {len(moved)} groups under parent {new_parent_id} "
        f"({len(failed)} failed) by user {user_id}"
    )

    return {
        "moved": moved,
        "failed": failed,
        "moved_count": len(moved),
        "failed_count": len(failed),
    }


def _topmost_groups(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep only the roots of a selection: a selected descendant moves with its selected ancestor."""
    paths = {row.get("group_path") or f"/{row['group_id']}/" for row in rows}
    return [
        row
        for row in rows
        if not any(
            other != (row.get("group_path") or f"/{row['group_id']}/")
            and (row.get("group_path") or f"/{row['group_id']}/").startswith(other)
            for other in paths
        )
    ]


def add_user_to_single_group(group_id: int, user_id: str, current_user_id: str) -> Dict[str, Any]:
    """
    Add user to group.

    Args:
        group_id (int): Group ID
        user_id (str): User ID to add
        current_user_id (str): Current user ID performing the action

    Returns:
        Dict[str, Any]: Group membership information

    Raises:
        NotFoundException: When user or group not found
        UnauthorizedError: When user doesn't have permission
        ValidationError: When the member does not belong to the group's tenant
    """
    # Check current user permission
    user_info = get_user_tenant_by_user_id(current_user_id)
    if not user_info:
        raise UnauthorizedError(f"User {current_user_id} not found")

    _require_group_management_role(user_info)

    # Check if group exists
    group = query_groups(group_id)
    if not group:
        raise NotFoundException(f"Group {group_id} not found")

    # An ADMIN may only change the members of a group of their own tenant.
    _require_group_in_tenant(group, user_info)
    _require_members_in_tenant([user_id], group["tenant_id"])

    # Check if user is already in group
    if check_user_in_group(user_id, group_id):
        return {
            "group_id": group_id,
            "user_id": user_id,
            "already_member": True
        }

    # Add user to group
    group_user_id = add_user_to_group(
        group_id=group_id,
        user_id=user_id,
        created_by=current_user_id
    )

    logger.info(f"Added user {user_id} to group {group_id} by user {current_user_id}")

    return {
        "group_user_id": group_user_id,
        "group_id": group_id,
        "user_id": user_id,
        "already_member": False
    }


def remove_user_from_single_group(group_id: int, user_id: str, current_user_id: str) -> bool:
    """
    Remove user from group.

    Args:
        group_id (int): Group ID
        user_id (str): User ID to remove
        current_user_id (str): Current user ID performing the action

    Returns:
        bool: Whether removal was successful

    Raises:
        NotFoundException: When user or group not found
        UnauthorizedError: When user doesn't have permission
    """
    # Check current user permission
    user_info = get_user_tenant_by_user_id(current_user_id)
    if not user_info:
        raise UnauthorizedError(f"User {current_user_id} not found")

    _require_group_management_role(user_info)

    # Check if group exists
    group = query_groups(group_id)
    if not group:
        raise NotFoundException(f"Group {group_id} not found")

    # An ADMIN may only change the members of a group of their own tenant.
    _require_group_in_tenant(group, user_info)

    # Remove user from group
    success = remove_user_from_group(
        group_id=group_id,
        user_id=user_id,
        updated_by=current_user_id
    )

    if success:
        logger.info(f"Removed user {user_id} from group {group_id} by user {current_user_id}")

    return success


def remove_group_members(group_id: int, user_ids: List[str], current_user_id: str) -> Dict[str, Any]:
    """Remove exactly the named members; concurrent additions or removals by others are not undone."""
    if not user_ids:
        raise ValidationError("user_ids is required for batch member removal")

    # Check user permission
    user_info = get_user_tenant_by_user_id(current_user_id)
    if not user_info:
        raise NotFoundException(f"User {current_user_id} not found")

    user_role = roles_from_record(user_info)
    if not is_tenant_admin(user_role):
        raise UnauthorizedError(f"User role {user_role} not authorized to manage group memberships")

    # An ADMIN may only change the members of a group of their own tenant.
    group = query_groups(group_id)
    if not group:
        raise NotFoundException(f"Group {group_id} not found")
    _require_group_in_tenant(group, user_info)

    requested_count = len(set(user_ids))
    removed_count = remove_users_from_group(
        group_id=group_id, user_ids=list(user_ids), updated_by=current_user_id
    )

    logger.info(
        f"Removed {removed_count} of {requested_count} selected members "
        f"from group {group_id} by user {current_user_id}"
    )

    return {
        "group_id": group_id,
        "removed_count": removed_count,
        "requested_count": requested_count,
    }


def get_group_users(group_id: int, *, tenant_id: str | None = None) -> List[Dict[str, Any]]:
    """
    Get all users in a group with their details.

    Args:
        group_id (int): Group ID

    Returns:
        List[Dict[str, Any]]: List of group user records with user details

    Raises:
        NotFoundException: When group not found
    """
    # Check if group exists
    group = query_groups(group_id)
    if not group or (tenant_id is not None and group.get('tenant_id') != tenant_id):
        raise NotFoundException(f"Group {group_id} not found")

    # Get group membership records
    group_memberships = query_group_users(group_id)

    filtered_users = []
    for membership in group_memberships:
        user_id = membership.get("user_id")
        if user_id:
            # Get user details from user_tenant table
            user_info = get_user_tenant_by_user_id(user_id)
            if user_info and (tenant_id is None or user_info.get('tenant_id') == tenant_id):
                filtered_users.append({
                    "id": user_id,  # Keep user_id as string
                    "username": user_info.get("user_email", ""),
                    "role": user_info.get("user_role", ""),
                    "roles": list(roles_from_record(user_info))
                })

    enrich_role_names(filtered_users)
    return enrich_cas_usernames(filtered_users, {"cas_username": "id"})


def add_user_to_groups(user_id: str, group_ids: List[int], current_user_id: str) -> List[Dict[str, Any]]:
    """Add a user to several groups; a failed group carries error, and the member limit also code/details."""
    results = []
    for group_id in group_ids:
        try:
            result = add_user_to_single_group(
                group_id, user_id, current_user_id)
            results.append(result)
        except Exception as e:
            logger.error(f"Failed to add user {user_id} to group {group_id}: {str(e)}")
            failed = {
                "group_id": group_id,
                "user_id": user_id,
                "error": str(e)
            }
            if isinstance(e, TenantResourceLimitError):
                # The structured limit lets the caller name the maximum instead
                # of only learning that this group failed.
                failed["code"] = e.code
                failed["details"] = e.details
            results.append(failed)

    return results


def update_group_members(group_id: int, user_ids: List[str], current_user_id: str) -> Dict[str, Any]:
    """Replace the member list with user_ids in one transaction; a refused list changes nothing."""
    # Check current user permission
    user_info = get_user_tenant_by_user_id(current_user_id)
    if not user_info:
        raise UnauthorizedError(f"User {current_user_id} not found")

    # Memberships are written by one call, so authorize the caller here.
    _require_group_management_role(user_info)

    # Check if group exists
    group = query_groups(group_id)
    if not group:
        raise NotFoundException(f"Group {group_id} not found")

    # An ADMIN may only change the members of a group of their own tenant.
    _require_group_in_tenant(group, user_info)
    # Judge the whole list before the write so a refused list changes nothing.
    _require_members_in_tenant(user_ids, group["tenant_id"])

    written = replace_group_members(group_id, user_ids, operator_id=current_user_id)

    logger.info(
        f"Updated group {group_id} members: added {written['added_count']}, "
        f"removed {written['removed_count']} by user {current_user_id}"
    )

    return {
        "group_id": group_id,
        "added_count": written["added_count"],
        "removed_count": written["removed_count"],
        "total_members": len(set(user_ids)),
    }
