# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Group service for managing groups and group memberships.
"""

import logging
from typing import Any, Dict, List, Optional, Union

from contracts.constants.constants import DEFAULT_GROUP_ID
from contracts.errors.exceptions import (
    NotFoundException,
    TenantResourceLimitError,
    UnauthorizedError,
    ValidationError,
)
from contracts.roles import GROUP_MANAGE_ROLES, has_any_role, roles_from_record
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
    count_users_by_group_ids,
    group_member_limit_error,
    modify_group,
    move_group_subtree,
    query_group_ids_by_user,
    query_group_tree,
    query_group_users,
    query_groups,
    query_groups_by_tenant,
    query_groups_by_user,
    remove_empty_group,
    remove_group_subtrees,
    remove_user_from_group,
    remove_users_from_group,
)
from management.db.identity.user_tenant import get_user_tenant_by_user_id, get_user_tenant_in_tenant
from management.services.permission.identity import tenants as tenant_service
from management.services.permission.identity.display import enrich_cas_usernames
from infrastructure.system_configuration.runtime import get_config_snapshot

logger = logging.getLogger(__name__)


def _is_platform_admin(user_info: Dict[str, Any]) -> bool:
    """SU is the platform administrator and may manage the groups of any tenant."""
    return has_any_role(roles_from_record(user_info), {"SU"})


def _require_group_in_tenant(
    group: Dict[str, Any], user_info: Dict[str, Any], *, kind: str = "Group"
) -> None:
    """
    Keep tenant administrators inside their own tenant.

    A group outside the caller's tenant is reported as not found: the caller
    must neither learn that another tenant's group exists nor receive a 401,
    which the frontend treats as an expired session.

    Args:
        group (Dict[str, Any]): Active group row
        user_info (Dict[str, Any]): Caller's user-tenant record
        kind (str): Noun naming the group in the message, such as "Parent group"

    Raises:
        NotFoundException: When a caller other than SU addresses a group of
            another tenant
    """
    if _is_platform_admin(user_info):
        return
    if str(group.get("tenant_id")) != str(user_info.get("tenant_id")):
        raise NotFoundException(f"{kind} {group.get('group_id')} not found")


def _require_caller_tenant(tenant_id: str, user_info: Dict[str, Any]) -> None:
    """
    Keep tenant administrators inside their own tenant when nothing is addressed yet.

    Creation names a tenant instead of an existing group, so there is no group
    row to hand to _require_group_in_tenant. The caller's tenant is compared
    before any parent or member is looked up: those checks run against the
    requested tenant and would confirm that a foreign parent group or member
    exists. The answer is the same whether or not the requested tenant exists.

    Args:
        tenant_id (str): Tenant the caller asked to act in
        user_info (Dict[str, Any]): Caller's user-tenant record

    Raises:
        NotFoundException: When a caller other than SU names a tenant other
            than their own, or has no tenant at all
    """
    if _is_platform_admin(user_info):
        return
    if not user_info.get("tenant_id") or str(tenant_id) != str(user_info.get("tenant_id")):
        raise NotFoundException(f"Tenant {tenant_id} not found")


def _require_groups_in_tenant(group_ids: List[int], user_info: Dict[str, Any]) -> None:
    """
    Require every requested group to exist and to belong to the caller's tenant.

    The whole request is rejected before anything is written, so a selection
    that mixes the caller's groups with foreign or missing IDs changes nothing.

    Args:
        group_ids (List[int]): Requested group IDs
        user_info (Dict[str, Any]): Caller's user-tenant record

    Raises:
        NotFoundException: When a requested group is missing, or when a caller
            other than SU requests a group of another tenant
    """
    if _is_platform_admin(user_info):
        return
    rows_by_id = {row.get("group_id"): row for row in query_groups(list(group_ids))}
    for group_id in group_ids:
        group = rows_by_id.get(group_id)
        if group is None:
            raise NotFoundException(f"Group {group_id} not found")
        _require_group_in_tenant(group, user_info)


def _raise_delete_rejection(group_id: int, child_count: int, member_count: int) -> None:
    """
    Raise the structured rejection for a delete refused inside the tenant lock.

    The counts come from the locked check. Display names are read afterwards
    because they only decorate the message.

    Raises:
        ValidationError: With payload reason HAS_CHILDREN or HAS_MEMBERS
    """
    if child_count > 0:
        message = "Delete or move child groups first"
        payload: Dict[str, Any] = {"reason": "HAS_CHILDREN", "message": message}
    else:
        members = get_group_users(group_id)
        member_names = [member.get("username") or member.get("id") for member in members[:5]]
        message = f"Group still has {member_count} members: {', '.join(member_names)}. Remove them first"
        payload = {
            "reason": "HAS_MEMBERS",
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
    """
    Get the full group tree of a tenant as a flat list ordered by creation time.

    Each item carries parent_group_id and group_path so the caller can assemble
    the tree; user_count is the number of direct members, fetched in one batch.

    Args:
        tenant_id (str): Tenant ID

    Returns:
        List[Dict[str, Any]]: Flat group rows with group_id, group_name,
        group_description, parent_group_id, group_path and user_count
    """
    rows = query_group_tree(tenant_id)
    group_ids = [row["group_id"] for row in rows if row.get("group_id")]
    counts = count_users_by_group_ids(group_ids) if group_ids else {}
    return [
        {
            "group_id": row.get("group_id"),
            "group_name": row.get("group_name"),
            "group_description": row.get("group_description"),
            "parent_group_id": row.get("parent_group_id"),
            "group_path": row.get("group_path"),
            "user_count": counts.get(row.get("group_id"), 0),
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
    """
    Create a new group, optionally under a parent and with initial members.

    Group creation and initial member binding share one transaction: any
    failure rolls back the whole creation. Hierarchy checks (parent existence
    and tenant, sibling name uniqueness, level cap, tenant group limit) run
    inside add_group under the tenant advisory lock.

    An administrator may only create groups in their own tenant; SU may
    create them in any tenant.

    Args:
        tenant_id (str): Tenant ID
        group_name (str): Group name
        group_description (Optional[str]): Group description
        user_id (str): Current user ID
        parent_group_id (Optional[int]): Parent group ID; None creates a top-level group
        user_ids (Optional[List[str]]): Users to join the new group; all must belong to the tenant

    Returns:
        Dict[str, Any]: Created group information including parent_group_id and group_path

    Raises:
        NotFoundException: When user or parent group not found, or when an ADMIN
            names a tenant other than their own
        UnauthorizedError: When user doesn't have permission
        ValidationError: When a member is cross-tenant, a sibling name duplicates,
            or the hierarchy would exceed the level limit
        TenantResourceLimitError: When the tenant group limit is reached
    """
    # Check user permission
    if user_id:
        user_info = get_user_tenant_by_user_id(user_id)
        if not user_info:
            raise NotFoundException(f"User {user_id} not found")

        user_role = roles_from_record(user_info)
        if not has_any_role(user_role, GROUP_MANAGE_ROLES):
            raise UnauthorizedError(f"User role {user_role} not authorized to create groups")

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
    """
    Update group information.

    Args:
        group_id (int): Group ID
        updates (Dict[str, Any]): Fields to update
        user_id (str): Current user ID

    Returns:
        bool: Whether update was successful

    Raises:
        NotFoundException: When user or group not found, or when an ADMIN
            addresses a group of another tenant
        UnauthorizedError: When user doesn't have permission
        ValidationError: When group name already exists under the same parent
    """
    # Check user permission
    user_info = get_user_tenant_by_user_id(user_id)
    if not user_info:
        raise NotFoundException(f"User {user_id} not found")

    user_role = roles_from_record(user_info)
    if not has_any_role(user_role, GROUP_MANAGE_ROLES):
        raise UnauthorizedError(f"User role {user_role} not authorized to update groups")

    # Check if group exists
    group = query_groups(group_id)
    if not group:
        raise NotFoundException(f"Group {group_id} not found")
    _require_group_in_tenant(group, user_info)

    # Sibling name uniqueness is checked by modify_group inside the tenant
    # lock, the only place where the answer cannot be outdated by a concurrent
    # rename before the update is written.
    success = modify_group(
        group_id=group_id,
        updates=updates,
        updated_by=user_id
    )

    if success:
        logger.info(f"Updated group {group_id} by user {user_id}")

    return success


def delete_group(group_id: int, user_id: str) -> bool:
    """
    Delete group after checking it has no active children and no members.

    Structured rejections carry a .payload dict on the ValidationError so the
    API layer can return a machine-readable reason for frontend localization.
    The child and member checks run in the same transaction as the delete,
    under the tenant lock, so a child created concurrently cannot be left
    behind under a deleted parent.

    Args:
        group_id (int): Group ID
        user_id (str): Current user ID

    Returns:
        bool: Whether deletion was successful

    Raises:
        NotFoundException: When user or group not found, or when an ADMIN
            addresses a group of another tenant
        UnauthorizedError: When user doesn't have permission
        ValidationError: With payload reason HAS_CHILDREN or HAS_MEMBERS when
            the group still has active child groups or members
    """
    # Check user permission
    user_info = get_user_tenant_by_user_id(user_id)
    if not user_info:
        raise NotFoundException(f"User {user_id} not found")

    user_role = roles_from_record(user_info)
    if not has_any_role(user_role, GROUP_MANAGE_ROLES):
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
    """
    Move a group under a new parent (None moves it to top level).

    All hierarchy checks run inside move_group_subtree under the tenant lock.
    Memberships, roles and resource grants are never touched: hierarchy is
    organizational only and permissions do not propagate along it.

    Args:
        group_id (int): Group to move
        new_parent_id (Optional[int]): New parent group ID; None moves to top level
        user_id (str): Current user ID

    Returns:
        Dict[str, Any]: group_id, parent_group_id, group_path and updated_count

    Raises:
        NotFoundException: When user, group or new parent not found, or when an
            ADMIN addresses a group of another tenant
        UnauthorizedError: When user doesn't have permission
        ValidationError: On cross-tenant parent, cycle, sibling name duplicate,
            or a move that would exceed the level limit
    """
    # Check user permission
    user_info = get_user_tenant_by_user_id(user_id)
    if not user_info:
        raise NotFoundException(f"User {user_id} not found")

    user_role = roles_from_record(user_info)
    if not has_any_role(user_role, GROUP_MANAGE_ROLES):
        raise UnauthorizedError(f"User role {user_role} not authorized to move groups")

    # An ADMIN may only move a group of their own tenant. The new parent is
    # covered as well: move_group_subtree requires it to share the group's
    # tenant.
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


def batch_delete_groups(group_ids: List[int], user_id: str) -> Dict[str, Any]:
    """
    Delete several groups at once, cascading into their whole active subtrees.

    The single-group delete_group refuses a group that still has children or
    members so ordinary deletes never silently drop data. A batch delete is an
    explicit cascade request, so this function removes the requested roots plus
    every active descendant and unbinds all their memberships in one
    transaction. The caller receives the full list of removed groups and the
    number of unbound memberships so the UI can state exactly what happened.

    Args:
        group_ids (List[int]): Root group IDs to delete
        user_id (str): Current user ID

    Returns:
        Dict[str, Any]: deleted_group_ids, deleted_count, unbound_member_count
            and the requested_count that was asked for

    Raises:
        NotFoundException: When the user or none of the requested groups exists,
            or when an ADMIN requests a missing group or a group of another tenant
        UnauthorizedError: When user doesn't have permission
        ValidationError: When no group ID is supplied
    """
    if not group_ids:
        raise ValidationError("group_ids is required for batch deletion")

    # Check user permission
    user_info = get_user_tenant_by_user_id(user_id)
    if not user_info:
        raise NotFoundException(f"User {user_id} not found")

    user_role = roles_from_record(user_info)
    if not has_any_role(user_role, GROUP_MANAGE_ROLES):
        raise UnauthorizedError(f"User role {user_role} not authorized to delete groups")

    # A tenant administrator may only delete groups of their own tenant. The
    # check precedes the cascade, which looks groups up by ID alone.
    _require_groups_in_tenant(group_ids, user_info)

    result = remove_group_subtrees(group_ids=group_ids, updated_by=user_id)

    logger.info(
        f"Batch deleted {result['deleted_count']} groups "
        f"(requested {len(group_ids)}, unbound {result['unbound_member_count']} memberships) by user {user_id}"
    )

    return {**result, "requested_count": len(group_ids)}


def batch_move_groups(group_ids: List[int], new_parent_id: Optional[int], user_id: str) -> Dict[str, Any]:
    """
    Move several groups under one new parent, each keeping its own subtree.

    Groups are moved one at a time through move_group_subtree so every existing
    hierarchy rule still applies (same tenant, no cycle, sibling name
    uniqueness, MAX_GROUP_LEVEL). A group whose move is rejected is reported as
    a failure and the remaining groups still move, because a batch selection is
    not an atomic unit: reporting "nothing moved" after the first collision
    would be worse than moving what is valid and naming what is not.

    Redundant roots are dropped first: when both an ancestor and its descendant
    are selected, moving the ancestor already carries the descendant along, and
    moving the descendant afterwards would relocate it out of the subtree it was
    just moved with.

    Args:
        group_ids (List[int]): Group IDs to move
        new_parent_id (Optional[int]): New parent group ID; None moves to top level
        user_id (str): Current user ID

    Returns:
        Dict[str, Any]: moved (list of per-group results), failed (list of
            group_id plus reason), moved_count and failed_count

    Raises:
        NotFoundException: When the user does not exist, or when an ADMIN
            requests a missing group, a group of another tenant, or a missing
            or foreign parent group
        UnauthorizedError: When user doesn't have permission
        ValidationError: When no group ID is supplied

    Any other error raised while moving one group, such as a database failure,
    propagates: it is not recorded as a rejection of that group.
    """
    if not group_ids:
        raise ValidationError("group_ids is required for batch moving")

    # Check user permission
    user_info = get_user_tenant_by_user_id(user_id)
    if not user_info:
        raise NotFoundException(f"User {user_id} not found")

    user_role = roles_from_record(user_info)
    if not has_any_role(user_role, GROUP_MANAGE_ROLES):
        raise UnauthorizedError(f"User role {user_role} not authorized to move groups")

    # A tenant administrator may only move groups of their own tenant, and
    # only under a parent of that tenant. move_group_subtree already requires
    # the parent to share the moved group's tenant, so the groups alone would
    # be enough; checking the parent here reports it before any group has
    # moved instead of as one rejection per group.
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
            # Only a rejected group is reported here. Any other failure, such
            # as a database error, is not a verdict on this one group: the
            # same condition would reject or corrupt the groups still to be
            # moved, so it is left to the API layer to answer with an error.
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
    """
    Keep only the rows that have no other requested row among their ancestors.

    Paths are canonical ("/1/5/12/"), so a requested group whose path starts
    with another requested group's path is already carried by that ancestor's
    subtree move.
    """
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
    """
    # Check current user permission
    user_info = get_user_tenant_by_user_id(current_user_id)
    if not user_info:
        raise UnauthorizedError(f"User {current_user_id} not found")

    # Check if group exists
    group = query_groups(group_id)
    if not group:
        raise NotFoundException(f"Group {group_id} not found")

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

    user_role = roles_from_record(user_info)
    if not has_any_role(user_role, GROUP_MANAGE_ROLES):
        raise UnauthorizedError(f"User role {user_role} not authorized to manage group memberships")

    # Check if group exists
    group = query_groups(group_id)
    if not group:
        raise NotFoundException(f"Group {group_id} not found")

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
    """
    Remove the selected members of a group and no other membership.

    The request names the users to remove and nothing else, so it does not
    depend on a member list read earlier. A member whom someone else added in
    the meantime is not named and stays. A selected member whom someone else
    already removed is not re-added, which a request that replaces the whole
    member list would do. Memberships in other groups are never touched.

    Args:
        group_id (int): Group ID
        user_ids (List[str]): Users to remove from the group
        current_user_id (str): Current user ID performing the action

    Returns:
        Dict[str, Any]: group_id, removed_count (memberships that ended) and
            requested_count (distinct users the request named)

    Raises:
        ValidationError: When no user ID is supplied
        NotFoundException: When the user or the group is not found, or when an
            ADMIN addresses a group of another tenant
        UnauthorizedError: When user doesn't have permission
    """
    if not user_ids:
        raise ValidationError("user_ids is required for batch member removal")

    # Check user permission
    user_info = get_user_tenant_by_user_id(current_user_id)
    if not user_info:
        raise NotFoundException(f"User {current_user_id} not found")

    user_role = roles_from_record(user_info)
    if not has_any_role(user_role, GROUP_MANAGE_ROLES):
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

    return enrich_cas_usernames(filtered_users, {"cas_username": "id"})


def add_user_to_groups(user_id: str, group_ids: List[int], current_user_id: str) -> List[Dict[str, Any]]:
    """
    Add user to multiple groups.

    Args:
        user_id (str): User ID to add
        group_ids (List[int]): List of group IDs
        current_user_id (str): Current user ID performing the action

    Returns:
        List[Dict[str, Any]]: List of group membership results. A group the
            user could not be added to carries "error" with the reason; when
            the reason is the member limit, the row also carries the "code"
            and "details" of that limit

    Raises:
        UnauthorizedError: When user doesn't have permission
    """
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
    """
    Update group members by setting the exact list of users that should be in the group.

    Args:
        group_id (int): Group ID
        user_ids (List[str]): List of user IDs that should be in the group
        current_user_id (str): Current user ID performing the action

    Returns:
        Dict[str, Any]: Update results with added/removed counts

    Raises:
        NotFoundException: When group not found
        UnauthorizedError: When user doesn't have permission
        TenantResourceLimitError: When the requested list holds more users
            than MAX_GROUP_MEMBERS, or when another writer fills the group
            while the list is being applied
    """
    # Check current user permission
    user_info = get_user_tenant_by_user_id(current_user_id)
    if not user_info:
        raise UnauthorizedError(f"User {current_user_id} not found")

    # Check if group exists
    group = query_groups(group_id)
    if not group:
        raise NotFoundException(f"Group {group_id} not found")

    # Get current group members
    current_members = get_group_users(group_id)
    current_user_ids = {str(member["id"]) for member in current_members}

    # Convert target user_ids to set for comparison
    target_user_ids = set(user_ids)

    # The request names the complete member list. A list longer than the
    # member limit can never be the outcome, so it is refused before any
    # membership is changed instead of being cut off at the limit.
    limit = get_config_snapshot().get("MAX_GROUP_MEMBERS")
    if len(target_user_ids) > limit:
        raise group_member_limit_error(len(target_user_ids), limit)

    # Find users to add and remove
    users_to_add = target_user_ids - current_user_ids
    users_to_remove = current_user_ids - target_user_ids

    added_count = 0
    removed_count = 0

    # Add new members
    for user_id in users_to_add:
        try:
            add_user_to_single_group(group_id, user_id, current_user_id)
            added_count += 1
        except TenantResourceLimitError:
            # Another writer filled the group after the check above. A count
            # smaller than requested would present a partial list as the result.
            raise
        except Exception as e:
            logger.error(f"Failed to add user {user_id} to group {group_id}: {str(e)}")

    # Remove old members
    for user_id in users_to_remove:
        try:
            remove_user_from_single_group(group_id, user_id, current_user_id)
            removed_count += 1
        except Exception as e:
            logger.error(f"Failed to remove user {user_id} from group {group_id}: {str(e)}")

    logger.info(f"Updated group {group_id} members: added {added_count}, removed {removed_count} by user {current_user_id}")

    return {
        "group_id": group_id,
        "added_count": added_count,
        "removed_count": removed_count,
        "total_members": len(target_user_ids)
    }
