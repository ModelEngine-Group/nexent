# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Database operations for group management
"""

from typing import Any, Dict, List, Optional, Union

from contracts.identity import normalize_group_name
from infrastructure.rdb import account_access
from infrastructure.rdb.orm import as_dict
from infrastructure.rdb.client import get_db_session
from management.db.models import TenantGroupInfo, TenantGroupUser
from management.services.permission.identity.group_tree import (
    MAX_GROUP_LEVEL,
    is_descendant,
    path_level,
    subtree_max_depth,
)
from management.utils.serialization import convert_string_to_list
from contracts.errors.exceptions import NotFoundException, TenantResourceLimitError, ValidationError
from infrastructure.system_configuration.runtime import get_config_snapshot
from sqlalchemy import case, func, or_, text

def query_groups(group_id: Union[int, str, List[int]]) -> Union[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Query group(s) by group ID(s)

    Args:
        group_id: Group ID(s) - can be int, comma-separated string, or list of ints

    Returns:
        Single group dict if int provided, list of group dicts if string/list provided
    """
    # Convert input to list of integers
    if isinstance(group_id, int):
        group_ids = [group_id]
        return_single = True
    elif isinstance(group_id, str):
        group_ids = convert_string_to_list(group_id)
        return_single = False
    elif isinstance(group_id, list):
        group_ids = group_id
        return_single = False
    else:
        raise ValueError("group_id must be int, str, or List[int]")

    if not group_ids:
        return [] if not return_single else None

    with get_db_session() as session:
        result = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.group_id.in_(group_ids), TenantGroupInfo.delete_flag == "N")
            .all()
        )

        groups = [as_dict(record) for record in result]

        # Return single result if single ID was provided
        if return_single:
            return groups[0] if groups else None
        else:
            return groups


def query_groups_by_tenant(
    tenant_id: str,
    page: Optional[int] = 1,
    page_size: Optional[int] = 20,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    search: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Query groups for a tenant with pagination and sorting

    Args:
        tenant_id (str): Tenant ID
        page (Optional[int]): Page number (1-based). If None, returns all data
        page_size (Optional[int]): Number of items per page. If None, returns all data
        sort_by (str): Field to sort by
        sort_order (str): Sort order (asc or desc)

    Returns:
        Dict[str, Any]: Dictionary containing groups list and total count
    """
    with get_db_session() as session:
        filters = [TenantGroupInfo.tenant_id == tenant_id, TenantGroupInfo.delete_flag == "N"]
        if search and search.strip():
            filters.append(TenantGroupInfo.group_name.ilike(f"%{search.strip()}%"))

        # Count after filtering, before pagination.
        total = session.query(TenantGroupInfo).filter(*filters).count()

        # Build base query
        query = session.query(TenantGroupInfo).filter(*filters)

        # Add sorting
        if sort_by == "created_at":
            if sort_order == "desc":
                query = query.order_by(TenantGroupInfo.create_time.desc())
            else:
                query = query.order_by(TenantGroupInfo.create_time.asc())

        # Apply pagination only if both page and page_size are provided
        if page is not None and page_size is not None:
            offset = (page - 1) * page_size
            result = query.offset(offset).limit(page_size).all()
        else:
            # Return all results when pagination is not specified
            result = query.all()

        return {"groups": [as_dict(record) for record in result], "total": total}


def query_group_tree(tenant_id: str) -> List[Dict[str, Any]]:
    """
    Return all active groups of a tenant ordered by create_time ascending.

    Rows include parent_group_id and group_path so callers can assemble the
    full tree from a single query.

    Args:
        tenant_id (str): Tenant ID

    Returns:
        List[Dict[str, Any]]: All active group records of the tenant
    """
    with get_db_session() as session:
        rows = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.tenant_id == tenant_id, TenantGroupInfo.delete_flag == "N")
            .order_by(TenantGroupInfo.create_time.asc())
            .all()
        )
        return [as_dict(record) for record in rows]


def _lock_tenant_groups(session, tenant_id: str) -> None:
    """
    Take the advisory lock that serializes every group write of one tenant.

    The lock is held until the surrounding transaction ends, so a check and
    the write that depends on it cannot be interleaved by another writer that
    takes the same lock. It is keyed by tenant, which means the caller must
    read a row to learn the tenant before locking; nothing else may be taken
    from that first read because it can predate the previous lock holder.
    """
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
        {"lock_key": f"tenant-group-limit:{tenant_id}"},
    )


def _active_roots(session, group_ids: List[int]) -> List[Any]:
    """Return the active rows among the requested group IDs."""
    return (
        session.query(TenantGroupInfo)
        .filter(TenantGroupInfo.group_id.in_(group_ids), TenantGroupInfo.delete_flag == "N")
        .all()
    )


def _normalize_group_name(group_name: Any) -> str:
    """
    Return the trimmed group name, or raise the validation error of a group write.

    The request models already apply the same rules. This is the check for
    every other caller of a group write, and it runs before a name is stored.
    """
    try:
        return normalize_group_name(group_name)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


def add_group(
    tenant_id: str,
    group_name: str,
    group_description: Optional[str] = None,
    created_by: Optional[str] = None,
    parent_group_id: Optional[int] = None,
    db_session=None,
) -> int:
    """
    Add a new group under an optional parent, guarded by the tenant lock.

    All hierarchy checks run inside the existing tenant advisory lock so
    concurrent writers cannot race past them. The name is checked there as
    well: it is stored without surrounding whitespace and must be 1 to
    GROUP_NAME_MAX_LENGTH characters long without the path separator. When
    db_session is provided the caller owns the transaction (used to create a
    group and bind its initial members atomically); otherwise this function
    owns the session lifecycle. Callers that omit parent_group_id keep the
    legacy top-level behavior.

    Args:
        tenant_id (str): Tenant ID
        group_name (str): Group name
        group_description (Optional[str]): Group description
        created_by (Optional[str]): Created by user
        parent_group_id (Optional[int]): Parent group ID; None creates a top-level group
        db_session: Optional caller-owned transaction

    Returns:
        int: Created group ID

    Raises:
        NotFoundException: When the parent group does not exist
        ValidationError: When the name is empty, too long or contains the path
            separator, when the parent belongs to another tenant, a sibling
            name duplicates, or the hierarchy would exceed MAX_GROUP_LEVEL
        TenantResourceLimitError: When the tenant group limit is reached
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        _lock_tenant_groups(session, tenant_id)
        group_name = _normalize_group_name(group_name)
        parent_path = "/"
        if parent_group_id is not None:
            parent = (
                session.query(TenantGroupInfo)
                .filter(TenantGroupInfo.group_id == parent_group_id, TenantGroupInfo.delete_flag == "N")
                .first()
            )
            if parent is None:
                raise NotFoundException(f"Parent group {parent_group_id} not found")
            if parent.tenant_id != tenant_id:
                raise ValidationError(f"Parent group {parent_group_id} does not belong to tenant {tenant_id}")
            parent_path = parent.group_path or "/"
        if _sibling_name_exists(session, tenant_id, group_name, parent_group_id):
            raise ValidationError(f"Group name '{group_name}' already exists under this parent")
        if parent_group_id is not None and path_level(parent_path) >= MAX_GROUP_LEVEL:
            raise ValidationError(f"Group hierarchy cannot exceed {MAX_GROUP_LEVEL} levels")
        group_count = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.tenant_id == tenant_id, TenantGroupInfo.delete_flag == "N")
            .count()
        )
        limit = get_config_snapshot().get("MAX_GROUPS_PER_TENANT")
        if group_count >= limit:
            error = TenantResourceLimitError(f"Tenant group limit reached: maximum {limit} groups per tenant")
            error.resource = "groups"
            error.scope = "tenant"
            error.limit = limit
            error.current_count = group_count
            raise error
        group = TenantGroupInfo(
            tenant_id=tenant_id,
            group_name=group_name,
            group_description=group_description,
            parent_group_id=parent_group_id,
            created_by=created_by,
            updated_by=created_by,
        )
        session.add(group)
        session.flush()  # To get the ID
        group.group_path = f"{parent_path}{group.group_id}/"
        session.flush()  # Persist the computed path
        return group.group_id


def modify_group(group_id: int, updates: Dict[str, Any], updated_by: Optional[str] = None) -> bool:
    """
    Modify group information

    Renaming takes the tenant advisory lock and checks the new name and the
    sibling name uniqueness inside it, so concurrent renames cannot collide
    and no name that breaks the rules is stored. Updates that only touch the
    description keep the lock-free path.

    Args:
        group_id (int): Group ID
        updates (Dict[str, Any]): Fields to update
        updated_by (Optional[str]): Updated by user

    Returns:
        bool: Whether update was successful

    Raises:
        ValidationError: When the new name is empty, too long or contains the
            path separator, or duplicates a sibling under the same parent
    """
    with get_db_session() as session:
        update_data = updates.copy()
        if updated_by:
            update_data["updated_by"] = updated_by

        if "group_name" in update_data:
            group = (
                session.query(TenantGroupInfo)
                .filter(TenantGroupInfo.group_id == group_id, TenantGroupInfo.delete_flag == "N")
                .first()
            )
            if group is None:
                return False
            _lock_tenant_groups(session, group.tenant_id)
            update_data["group_name"] = _normalize_group_name(update_data["group_name"])
            if _sibling_name_exists(
                session, group.tenant_id, update_data["group_name"], group.parent_group_id, exclude_group_id=group_id
            ):
                raise ValidationError(f"Group name '{update_data['group_name']}' already exists under this parent")

        result = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.group_id == group_id, TenantGroupInfo.delete_flag == "N")
            .update(update_data, synchronize_session=False)
        )

        return result > 0


def move_group_subtree(group_id: int, new_parent_id: Optional[int], updated_by: Optional[str] = None) -> int:
    """
    Move a group and its active subtree under a new parent in one transaction.

    All checks run inside the tenant advisory lock: the new parent must exist
    in the same tenant, the target may not be the group itself or one of its
    descendants, no sibling under the new parent may share the group name, and
    the relocated subtree must stay within MAX_GROUP_LEVEL. A single UPDATE
    then replaces the path prefix of the group and all active (delete_flag='N')
    descendants and sets the group's own parent_group_id. Soft-deleted rows
    keep their old paths because every read path filters them out.

    Args:
        group_id (int): Group to move
        new_parent_id (Optional[int]): New parent group ID; None moves to top level
        updated_by (Optional[str]): User performing the move

    Returns:
        int: Number of active rows whose path was updated (self plus descendants)

    Raises:
        NotFoundException: When the group or the new parent does not exist
        ValidationError: On cross-tenant parent, cycle, sibling name duplicate,
            or a move that would exceed the level limit
    """
    with get_db_session() as session:
        # The lock is keyed by tenant, so the row is read once before locking.
        # Only tenant_id is taken from this first read.
        group = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.group_id == group_id, TenantGroupInfo.delete_flag == "N")
            .first()
        )
        if group is None:
            raise NotFoundException(f"Group {group_id} not found")
        tenant_id = group.tenant_id
        _lock_tenant_groups(session, tenant_id)
        # Re-read the row now that the lock is held. A move or delete of this
        # group may have committed while this transaction waited for the lock,
        # and every decision below must use that committed path instead of the
        # snapshot read above.
        session.refresh(group)
        if group.delete_flag != "N":
            raise NotFoundException(f"Group {group_id} not found")
        old_path = group.group_path or f"/{group_id}/"
        new_parent_path = "/"
        if new_parent_id is not None:
            if new_parent_id == group_id:
                raise ValidationError("Cannot move a group under itself or its descendants")
            parent = (
                session.query(TenantGroupInfo)
                .filter(TenantGroupInfo.group_id == new_parent_id, TenantGroupInfo.delete_flag == "N")
                .first()
            )
            if parent is None:
                raise NotFoundException(f"Parent group {new_parent_id} not found")
            if parent.tenant_id != tenant_id:
                raise ValidationError(f"Parent group {new_parent_id} does not belong to tenant {tenant_id}")
            new_parent_path = parent.group_path or "/"
            if is_descendant(new_parent_path, old_path):
                raise ValidationError("Cannot move a group under itself or its descendants")
        if _sibling_name_exists(session, tenant_id, group.group_name, new_parent_id, exclude_group_id=group_id):
            raise ValidationError(f"Group name '{group.group_name}' already exists under this parent")
        subtree_rows = (
            session.query(TenantGroupInfo)
            .filter(
                TenantGroupInfo.tenant_id == tenant_id,
                TenantGroupInfo.delete_flag == "N",
                TenantGroupInfo.group_path.like(f"{old_path}%"),
            )
            .all()
        )
        deepest = subtree_max_depth(subtree_rows)
        own_level = path_level(old_path)
        if path_level(new_parent_path) + (deepest - own_level + 1) > MAX_GROUP_LEVEL:
            raise ValidationError(f"Move would exceed the {MAX_GROUP_LEVEL}-level limit")
        new_prefix = f"{new_parent_path}{group_id}/"
        update_values: Dict[str, Any] = {
            "group_path": func.concat(
                new_prefix, func.substring(TenantGroupInfo.group_path, len(old_path) + 1)
            ),
            "parent_group_id": case(
                (TenantGroupInfo.group_id == group_id, new_parent_id),
                else_=TenantGroupInfo.parent_group_id,
            ),
        }
        if updated_by:
            update_values["updated_by"] = updated_by
        updated_count = (
            session.query(TenantGroupInfo)
            .filter(
                TenantGroupInfo.tenant_id == tenant_id,
                TenantGroupInfo.delete_flag == "N",
                TenantGroupInfo.group_path.like(f"{old_path}%"),
            )
            .update(update_values, synchronize_session=False)
        )
        return updated_count


def remove_group(
    group_id: int, updated_by: Optional[str] = None, db_session=None
) -> bool:
    """
    Remove group (soft delete) and all its user relationships

    Args:
        group_id (int): Group ID
        updated_by (Optional[str]): Updated by user
        db_session: Optional caller-owned transaction, used by remove_empty_group

    Returns:
        bool: Whether removal was successful
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        update_data: Dict[str, Any] = {"delete_flag": "Y"}
        if updated_by:
            update_data["updated_by"] = updated_by

        # Soft delete the group
        result = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.group_id == group_id, TenantGroupInfo.delete_flag == "N")
            .update(update_data, synchronize_session=False)
        )

        # Soft delete all user-group relationships for this group
        session.query(TenantGroupUser).filter(
            TenantGroupUser.group_id == group_id, TenantGroupUser.delete_flag == "N"
        ).update(update_data, synchronize_session=False)

        return result > 0


def remove_empty_group(group_id: int, updated_by: Optional[str] = None) -> Dict[str, Any]:
    """
    Soft delete a group only while it has no active child groups and no members.

    The child check, the member check and the delete share one transaction and
    run under the tenant advisory lock that add_group, modify_group and
    move_group_subtree take. A child created concurrently therefore either
    commits before the check, and the delete is refused, or waits for the lock
    and finds its parent gone; it can no longer survive under a deleted parent.

    Args:
        group_id (int): Group ID
        updated_by (Optional[str]): Updated by user

    Returns:
        Dict[str, Any]: deleted (False when a check refused the delete) with
            child_count and member_count as counted inside the lock; a refused
            delete reports the count that refused it and zero for the other

    Raises:
        NotFoundException: When the group is not active, including when it was
            deleted while this call waited for the lock
    """
    with get_db_session() as session:
        # The lock is keyed by tenant, so the row is read once before locking.
        group = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.group_id == group_id, TenantGroupInfo.delete_flag == "N")
            .first()
        )
        if group is None:
            raise NotFoundException(f"Group {group_id} not found")
        _lock_tenant_groups(session, group.tenant_id)
        # Decide on the row as committed before the lock was granted.
        session.refresh(group)
        if group.delete_flag != "N":
            raise NotFoundException(f"Group {group_id} not found")
        child_count = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.parent_group_id == group_id, TenantGroupInfo.delete_flag == "N")
            .count()
        )
        if child_count > 0:
            return {"deleted": False, "child_count": child_count, "member_count": 0}
        member_count = (
            session.query(TenantGroupUser)
            .filter(TenantGroupUser.group_id == group_id, TenantGroupUser.delete_flag == "N")
            .count()
        )
        if member_count > 0:
            return {"deleted": False, "child_count": 0, "member_count": member_count}
        if not remove_group(group_id, updated_by, db_session=session):
            # Removed between the check and the update by a writer that takes
            # no tenant lock, such as the tenant cascade.
            raise NotFoundException(f"Group {group_id} not found")
        return {"deleted": True, "child_count": 0, "member_count": 0}


def remove_group_subtrees(group_ids: List[int], updated_by: Optional[str] = None) -> Dict[str, Any]:
    """
    Soft delete several groups together with their whole active subtrees.

    Unlike remove_group this never rejects a group for still having children or
    members: callers asked for a cascade delete, so descendants are collected by
    path prefix and every membership row of the collected groups is unbound in
    the same transaction. Rows of a soft-deleted ancestor that already sit under
    a deleted path stay untouched because only active (delete_flag='N') rows are
    read and written.

    The subtree is collected under the tenant advisory lock that add_group,
    modify_group, move_group_subtree and add_user_to_group take. A child, a
    member or a relocated group therefore either commits before the cascade
    and is removed with it, or waits for the lock and finds its parent gone;
    it can no longer outlive the parent it belongs to. A selection that spans
    several tenants, which only SU can make, locks every tenant involved in
    one fixed order, so two such selections always lock in the same order and
    the whole cascade stays one transaction.

    Args:
        group_ids (List[int]): Root group IDs to delete; descendants follow
        updated_by (Optional[str]): Updated by user

    Returns:
        Dict[str, Any]: deleted_group_ids (every group removed, roots first),
            deleted_count and unbound_member_count

    Raises:
        NotFoundException: When none of the requested groups is active, also
            when the last of them was deleted while this call waited for the lock
    """
    if not group_ids:
        return {"deleted_group_ids": [], "deleted_count": 0, "unbound_member_count": 0}

    with get_db_session() as session:
        # The locks are keyed by tenant, so the roots are read once before
        # locking. Only tenant_id is taken from this first read.
        roots = _active_roots(session, group_ids)
        if not roots:
            raise NotFoundException("None of the requested groups were found")
        for tenant_id in sorted({root.tenant_id for root in roots}):
            _lock_tenant_groups(session, tenant_id)
        # Re-read the roots now that the locks are held. A group created or
        # moved below a root, or a root deleted by the previous lock holder,
        # is then decided on as committed instead of on the snapshot above.
        roots = _active_roots(session, group_ids)
        if not roots:
            raise NotFoundException("None of the requested groups were found")

        # Path prefixes are canonical ("/1/5/12/"), so a LIKE on each root path
        # collects the subtree without confusing "/1/5/" with "/1/50/".
        paths = [root.group_path or f"/{root.group_id}/" for root in roots]
        subtree_filter = or_(*[TenantGroupInfo.group_path.like(f"{path}%") for path in paths])
        subtree_rows = (
            session.query(TenantGroupInfo)
            .filter(
                TenantGroupInfo.delete_flag == "N",
                subtree_filter,
            )
            .all()
        )
        # De-duplicate: a group can be both a requested root and a descendant of
        # another requested root.
        targets = {row.group_id: row for row in subtree_rows}
        target_ids = list(targets)

        update_data: Dict[str, Any] = {"delete_flag": "Y"}
        if updated_by:
            update_data["updated_by"] = updated_by

        deleted_count = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.group_id.in_(target_ids), TenantGroupInfo.delete_flag == "N")
            .update(update_data, synchronize_session=False)
        )
        unbound_member_count = (
            session.query(TenantGroupUser)
            .filter(TenantGroupUser.group_id.in_(target_ids), TenantGroupUser.delete_flag == "N")
            .update(update_data, synchronize_session=False)
        )

        # Roots first, then descendants by path depth so the caller can report a
        # stable order.
        ordered_ids = sorted(
            target_ids,
            key=lambda gid: (path_level(targets[gid].group_path or f"/{gid}/"), gid),
        )
        return {
            "deleted_group_ids": ordered_ids,
            "deleted_count": deleted_count,
            "unbound_member_count": unbound_member_count,
        }


def group_member_limit_error(current_count: int, limit: int) -> TenantResourceLimitError:
    """
    Build the structured rejection raised when a group cannot take another member.

    Args:
        current_count (int): Members the group holds, or the number requested
        limit (int): Configured maximum number of members of one group

    Returns:
        TenantResourceLimitError: resource "group_members" with the limit and
            the count that reached it, in the shape of the tenant group quota
    """
    return TenantResourceLimitError(
        f"Group member limit reached: maximum {limit} members per group",
        resource="group_members",
        scope="group",
        limit=limit,
        current_count=current_count,
    )


def add_user_to_group(group_id: int, user_id: str, created_by: Optional[str] = None, db_session=None) -> int:
    """
    Add user to group.

    The member limit of the group (MAX_GROUP_MEMBERS) is checked inside the
    tenant advisory lock, together with the count it is compared against. Two
    requests that add the last free places of a group therefore run one after
    the other, and the second one sees the member the first one committed.
    The same lock is taken by the cascade delete of a group, so a membership
    cannot be written to a group that is being deleted.

    Args:
        group_id (int): Group ID
        user_id (str): User ID
        created_by (Optional[str]): Created by user
        db_session: Optional caller-owned transaction, such as API-only batch creation

    Returns:
        int: Created group user ID

    Raises:
        NotFoundException: When the group is not active, including when it was
            deleted while this call waited for the lock
        TenantResourceLimitError: When the group already holds MAX_GROUP_MEMBERS
            members
    """
    limit = get_config_snapshot().get("MAX_GROUP_MEMBERS")
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        # The lock is keyed by tenant, so the row is read once before locking.
        # Only tenant_id is taken from this first read.
        group = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.group_id == group_id, TenantGroupInfo.delete_flag == "N")
            .first()
        )
        if group is None:
            raise NotFoundException(f"Group {group_id} not found")
        _lock_tenant_groups(session, group.tenant_id)
        # Decide on the row as committed before the lock was granted: a delete
        # of this group may have committed while this call waited for the lock.
        session.refresh(group)
        if group.delete_flag != "N":
            raise NotFoundException(f"Group {group_id} not found")
        member_count = (
            session.query(TenantGroupUser)
            .filter(TenantGroupUser.group_id == group_id, TenantGroupUser.delete_flag == "N")
            .count()
        )
        if member_count >= limit:
            raise group_member_limit_error(member_count, limit)
        group_user = TenantGroupUser(group_id=group_id, user_id=user_id, created_by=created_by, updated_by=created_by)
        session.add(group_user)
        session.flush()  # To get the ID
        return group_user.group_user_id


def replace_group_members(group_id: int, user_ids: List[str], operator_id: Optional[str] = None) -> Dict[str, int]:
    """
    Set the member list of one group to exactly user_ids, in one transaction.

    The member limit is compared against the requested list instead of the
    current member count, so a group that already holds MAX_GROUP_MEMBERS
    members can still swap one member for another. The removals and the
    additions are decided and written inside the tenant advisory lock, so no
    other writer can change the memberships in between and the group is never
    left holding a part of the requested list.

    Args:
        group_id (int): Group ID
        user_ids (List[str]): The complete list of users the group should hold
        operator_id (Optional[str]): User performing the change

    Returns:
        Dict[str, int]: added_count and removed_count of the memberships written

    Raises:
        NotFoundException: When the group is not active, including when it was
            deleted while this call waited for the lock
        TenantResourceLimitError: When the requested list holds more users
            than MAX_GROUP_MEMBERS
    """
    limit = get_config_snapshot().get("MAX_GROUP_MEMBERS")
    target_user_ids = set(user_ids)
    with get_db_session() as session:
        # The lock is keyed by tenant, so the row is read once before locking.
        # Only tenant_id is taken from this first read.
        group = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.group_id == group_id, TenantGroupInfo.delete_flag == "N")
            .first()
        )
        if group is None:
            raise NotFoundException(f"Group {group_id} not found")
        _lock_tenant_groups(session, group.tenant_id)
        # Decide on the row as committed before the lock was granted: a delete
        # of this group may have committed while this call waited for the lock.
        session.refresh(group)
        if group.delete_flag != "N":
            raise NotFoundException(f"Group {group_id} not found")

        # The requested list is the outcome, so the limit is checked against
        # its length before anything is written. A list that fits is applied
        # as a whole, whatever the group holds at this moment.
        if len(target_user_ids) > limit:
            raise group_member_limit_error(len(target_user_ids), limit)

        current_user_ids = {
            row[0]
            for row in session.query(TenantGroupUser.user_id)
            .filter(TenantGroupUser.group_id == group_id, TenantGroupUser.delete_flag == "N")
            .all()
        }
        users_to_add = target_user_ids - current_user_ids
        users_to_remove = current_user_ids - target_user_ids

        removed_count = 0
        if users_to_remove:
            update_data: Dict[str, Any] = {"delete_flag": "Y"}
            if operator_id:
                update_data["updated_by"] = operator_id
            removed_count = (
                session.query(TenantGroupUser)
                .filter(
                    TenantGroupUser.group_id == group_id,
                    TenantGroupUser.user_id.in_(list(users_to_remove)),
                    TenantGroupUser.delete_flag == "N",
                )
                .update(update_data, synchronize_session=False)
            )

        for user_id in users_to_add:
            session.add(
                TenantGroupUser(
                    group_id=group_id, user_id=user_id, created_by=operator_id, updated_by=operator_id
                )
            )
        session.flush()

        return {"added_count": len(users_to_add), "removed_count": removed_count}


def remove_user_from_group(group_id: int, user_id: str, updated_by: Optional[str] = None) -> bool:
    """
    Remove user from group

    Args:
        group_id (int): Group ID
        user_id (str): User ID
        updated_by (Optional[str]): Updated by user

    Returns:
        bool: Whether removal was successful
    """
    with get_db_session() as session:
        update_data: Dict[str, Any] = {"delete_flag": "Y"}
        if updated_by:
            update_data["updated_by"] = updated_by

        result = (
            session.query(TenantGroupUser)
            .filter(
                TenantGroupUser.group_id == group_id,
                TenantGroupUser.user_id == user_id,
                TenantGroupUser.delete_flag == "N",
            )
            .update(update_data, synchronize_session=False)
        )

        return result > 0


def remove_users_from_group(
    group_id: int, user_ids: List[str], updated_by: Optional[str] = None
) -> int:
    """
    Soft delete the memberships of the selected users of one group.

    Only the membership rows named in user_ids are written. The memberships
    of other users, including users added after the caller read the group, are
    neither read nor changed, and no membership is created: a listed user who
    is not an active member simply contributes nothing to the result.

    Args:
        group_id (int): Group ID
        user_ids (List[str]): Users whose membership of the group ends
        updated_by (Optional[str]): User performing the removal

    Returns:
        int: Number of memberships removed; a user who was not an active
            member is not counted
    """
    if not user_ids:
        return 0
    with get_db_session() as session:
        update_data: Dict[str, Any] = {"delete_flag": "Y"}
        if updated_by:
            update_data["updated_by"] = updated_by

        return (
            session.query(TenantGroupUser)
            .filter(
                TenantGroupUser.group_id == group_id,
                TenantGroupUser.user_id.in_(user_ids),
                TenantGroupUser.delete_flag == "N",
            )
            .update(update_data, synchronize_session=False)
        )


def query_group_users(group_id: int) -> List[Dict[str, Any]]:
    """
    Query all users in a group

    Args:
        group_id (int): Group ID

    Returns:
        List[Dict[str, Any]]: List of group user records
    """
    with get_db_session() as session:
        result = (
            session.query(TenantGroupUser)
            .filter(TenantGroupUser.group_id == group_id, TenantGroupUser.delete_flag == "N")
            .all()
        )

        return [as_dict(record) for record in result]


def query_group_ids_by_user_in_tenant(user_id: str, tenant_id: str) -> List[int]:
    return account_access.query_group_ids_by_user_in_tenant(user_id, tenant_id, session_factory=get_db_session)


def filter_tenant_group_ids(group_ids: List[int], tenant_id: str) -> List[int]:
    return account_access.filter_tenant_group_ids(group_ids, tenant_id, session_factory=get_db_session)


def query_group_ids_by_user(user_id: str) -> List[int]:
    """
    Query all group IDs for a user

    Args:
        user_id (str): User ID

    Returns:
        List[int]: List of group IDs
    """
    with get_db_session() as session:
        result = (
            session.query(TenantGroupUser.group_id)
            .filter(TenantGroupUser.user_id == user_id, TenantGroupUser.delete_flag == "N")
            .all()
        )

        return [record[0] for record in result]


def query_groups_by_user(user_id: str) -> List[Dict[str, Any]]:
    """
    Query all groups for a user

    Args:
        user_id (str): User ID

    Returns:
        List[Dict[str, Any]]: List of group records
    """
    with get_db_session() as session:
        result = (
            session.query(TenantGroupInfo)
            .join(TenantGroupUser, TenantGroupInfo.group_id == TenantGroupUser.group_id)
            .filter(
                TenantGroupUser.user_id == user_id,
                TenantGroupUser.delete_flag == "N",
                TenantGroupInfo.delete_flag == "N",
            )
            .all()
        )

        return [as_dict(record) for record in result]


def query_groups_by_users(user_ids: List[str]) -> Dict[str, List[str]]:
    """
    Batch query group names for multiple users in a single query.

    Args:
        user_ids: List of user IDs

    Returns:
        Dict mapping user_id -> list of group names
    """
    if not user_ids:
        return {}

    result_map: Dict[str, List[str]] = {uid: [] for uid in user_ids}

    with get_db_session() as session:
        rows = (
            session.query(TenantGroupUser.user_id, TenantGroupInfo.group_name)
            .join(
                TenantGroupInfo,
                TenantGroupInfo.group_id == TenantGroupUser.group_id,
            )
            .filter(
                TenantGroupUser.user_id.in_(user_ids),
                TenantGroupUser.delete_flag == "N",
                TenantGroupInfo.delete_flag == "N",
            )
            .all()
        )
        for uid, group_name in rows:
            result_map[uid].append(group_name)

    return result_map


def query_group_ids_by_users(user_ids: List[str]) -> Dict[str, List[int]]:
    """
    Batch query direct-membership group IDs for multiple users.

    Uses the same join as query_groups_by_users so names and IDs stay
    consistent for the same membership rows.

    Args:
        user_ids: List of user IDs

    Returns:
        Dict mapping user_id -> list of group IDs
    """
    if not user_ids:
        return {}

    result_map: Dict[str, List[int]] = {uid: [] for uid in user_ids}

    with get_db_session() as session:
        rows = (
            session.query(TenantGroupUser.user_id, TenantGroupInfo.group_id)
            .join(
                TenantGroupInfo,
                TenantGroupInfo.group_id == TenantGroupUser.group_id,
            )
            .filter(
                TenantGroupUser.user_id.in_(user_ids),
                TenantGroupUser.delete_flag == "N",
                TenantGroupInfo.delete_flag == "N",
            )
            .all()
        )
        for uid, group_id in rows:
            result_map[uid].append(group_id)

    return result_map


def check_user_in_group(user_id: str, group_id: int) -> bool:
    """
    Check if user is in a specific group

    Args:
        user_id (str): User ID
        group_id (int): Group ID

    Returns:
        bool: Whether user is in the group
    """
    with get_db_session() as session:
        result = (
            session.query(TenantGroupUser)
            .filter(
                TenantGroupUser.group_id == group_id,
                TenantGroupUser.user_id == user_id,
                TenantGroupUser.delete_flag == "N",
            )
            .first()
        )

        return result is not None


def count_users_by_group_ids(group_ids: List[int]) -> Dict[int, int]:
    """Count active membership rows for a page of groups in one query."""
    if not group_ids:
        return {}
    from sqlalchemy import func

    with get_db_session() as session:
        rows = session.query(TenantGroupUser.group_id, func.count()).filter(
            TenantGroupUser.group_id.in_(group_ids), TenantGroupUser.delete_flag == "N"
        ).group_by(TenantGroupUser.group_id).all()
        return {group_id: count for group_id, count in rows}


def remove_user_from_all_groups(user_id: str, removed_by: str) -> int:
    """
    Remove user from all groups (soft delete)

    Args:
        user_id (str): User ID to remove
        removed_by (str): User who performed the removal

    Returns:
        int: Number of group memberships removed
    """
    with get_db_session() as session:
        result = (
            session.query(TenantGroupUser)
            .filter(TenantGroupUser.user_id == user_id, TenantGroupUser.delete_flag == "N")
            .update(
                {
                    "delete_flag": "Y",
                    "updated_by": removed_by,
                    "update_time": "NOW()",  # This will be handled by the database trigger
                }
            )
        )

        return result


def _sibling_name_exists(
    session,
    tenant_id: str,
    group_name: str,
    parent_group_id: Optional[int],
    exclude_group_id: Optional[int] = None,
) -> bool:
    """
    Check name uniqueness among active groups sharing the same parent.

    Runs on the caller's session so the check shares the tenant advisory lock
    with the surrounding write. parent_group_id=None matches top-level
    groups (parent_group_id IS NULL).
    """
    query = session.query(TenantGroupInfo).filter(
        TenantGroupInfo.tenant_id == tenant_id,
        TenantGroupInfo.group_name == group_name,
        TenantGroupInfo.delete_flag == "N",
    )
    if parent_group_id is None:
        query = query.filter(TenantGroupInfo.parent_group_id.is_(None))
    else:
        query = query.filter(TenantGroupInfo.parent_group_id == parent_group_id)
    if exclude_group_id is not None:
        query = query.filter(TenantGroupInfo.group_id != exclude_group_id)
    return query.first() is not None
