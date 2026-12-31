# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Database operations for group management
"""

from typing import Any, Dict, List, Optional, Set, Union

from contracts.access.identity import normalize_group_name
from infrastructure.rdb import account_access
from infrastructure.rdb.orm import as_dict
from infrastructure.rdb.client import get_db_session
from management.db.models import TenantGroupInfo, TenantGroupUser, UserAccount, UserTenant
from management.utils.group_tree import (
    MAX_GROUP_LEVEL,
    is_descendant,
    path_ids,
    path_level,
    subtree_max_depth,
)
from infrastructure.rdb.serialization import convert_string_to_list
from contracts.errors.exceptions import NotFoundException, TenantResourceLimitError, ValidationError
from infrastructure.system_configuration.runtime import get_config_snapshot
from sqlalchemy import and_, case, func, or_, text, update
from permission.authorization.grant_storage import delete_by_group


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
    """Return all active groups of a tenant ordered by create_time, with parent and path."""
    with get_db_session() as session:
        rows = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.tenant_id == tenant_id, TenantGroupInfo.delete_flag == "N")
            .order_by(TenantGroupInfo.create_time.asc())
            .all()
        )
        return [as_dict(record) for record in rows]


def lock_tenant_groups(session, tenant_id: str) -> None:
    """Take the tenant-wide advisory lock held until the transaction ends."""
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
    """Return the trimmed group name, or raise the validation error of a group write."""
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
    """Add a group under an optional parent; hierarchy checks run inside the tenant lock.

    With db_session the caller owns the transaction; otherwise this function owns it.
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        lock_tenant_groups(session, tenant_id)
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
            parent_path = parent.group_path or f"/{parent_group_id}/"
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
    """Modify group information; renames check name rules and sibling uniqueness under the tenant lock."""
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
            lock_tenant_groups(session, group.tenant_id)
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
    """Move a group and its active subtree under a new parent in one transaction under the tenant lock.

    One UPDATE rewrites the path prefix of all active descendants; soft-deleted rows keep their paths.
    """
    with get_db_session() as session:
        # First read only learns the tenant for the lock key.
        group = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.group_id == group_id, TenantGroupInfo.delete_flag == "N")
            .first()
        )
        if group is None:
            raise NotFoundException(f"Group {group_id} not found")
        tenant_id = group.tenant_id
        lock_tenant_groups(session, tenant_id)
        # Re-read after the lock: decide on the committed path, not the snapshot above.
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
            new_parent_path = parent.group_path or f"/{new_parent_id}/"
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
    """Soft delete a group and all its user memberships; db_session lets the caller own the transaction."""
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        update_data: Dict[str, Any] = {"delete_flag": "Y"}
        if updated_by:
            update_data["updated_by"] = updated_by

        # Soft delete the group
        tenant_id = session.scalar(
            update(TenantGroupInfo)
            .where(TenantGroupInfo.group_id == group_id, TenantGroupInfo.delete_flag == "N")
            .values(**update_data)
            .returning(TenantGroupInfo.tenant_id)
        )
        if tenant_id is None:
            return False

        # Soft delete all user-group relationships for this group
        session.query(TenantGroupUser).filter(
            TenantGroupUser.group_id == group_id, TenantGroupUser.delete_flag == "N"
        ).update(update_data, synchronize_session=False)

        delete_by_group(session, tenant_id=tenant_id, group_id=group_id, actor_id=updated_by)
        return True


def remove_empty_group(group_id: int, updated_by: Optional[str] = None) -> Dict[str, Any]:
    """Soft delete a group only while it has no active children and no members, checked under the tenant lock."""
    with get_db_session() as session:
        # The lock is keyed by tenant, so the row is read once before locking.
        group = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.group_id == group_id, TenantGroupInfo.delete_flag == "N")
            .first()
        )
        if group is None:
            raise NotFoundException(f"Group {group_id} not found")
        lock_tenant_groups(session, group.tenant_id)
        # Decide on the row as committed before the lock was granted.
        session.refresh(group)
        if group.delete_flag != "N":
            raise NotFoundException(f"Group {group_id} not found")
        child_count = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.parent_group_id == group_id, TenantGroupInfo.delete_flag == "N")
            .count()
        )
        member_count = (
            session.query(TenantGroupUser)
            .filter(TenantGroupUser.group_id == group_id, TenantGroupUser.delete_flag == "N")
            .count()
        )
        # Both blockers are counted under the lock so one rejection can report
        # them together; the members must not surface only after the children
        # are gone.
        if child_count > 0 or member_count > 0:
            return {"deleted": False, "child_count": child_count, "member_count": member_count}
        if not remove_group(group_id, updated_by, db_session=session):
            # Removed between the check and the update by a writer that takes
            # no tenant lock, such as the tenant cascade.
            raise NotFoundException(f"Group {group_id} not found")
        return {"deleted": True, "child_count": 0, "member_count": 0}


def remove_group_subtrees(
    group_ids: List[int],
    updated_by: Optional[str] = None,
    expected_group_ids: Optional[List[int]] = None,
    expected_member_binding_count: Optional[int] = None,
) -> Dict[str, Any]:
    """Cascade soft delete of the requested roots and their active subtrees in one transaction.

    Multi-tenant selections lock every tenant in a fixed order; memberships of all collected groups are unbound.

    When the caller supplies the scope it confirmed (expected_group_ids and/or
    expected_member_binding_count), the collected targets are compared against it
    under the tenant lock before anything is written: a mismatch means the subtree
    changed since the preview, so the delete is refused with a structured
    SCOPE_CHANGED rejection instead of removing a different set of groups. Callers
    that pass neither keep the historical unconditional behaviour.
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
            lock_tenant_groups(session, tenant_id)
        # Re-read the roots now that the locks are held.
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

        # Roots first, then descendants by path depth so the caller can report a
        # stable order. Computed before the write so a scope rejection can name
        # the same set the delete would have removed.
        ordered_ids = sorted(
            target_ids,
            key=lambda gid: (path_level(targets[gid].group_path or f"/{gid}/"), gid),
        )

        # Validate the confirmed scope under the lock, before any write. The
        # binding count is read only when the caller asked to check it (or when
        # a group-set mismatch needs the actual count for the rejection payload).
        if expected_group_ids is not None and set(expected_group_ids) != set(target_ids):
            _raise_scope_changed(session, target_ids, ordered_ids)
        if expected_member_binding_count is not None:
            actual_binding_count = (
                session.query(TenantGroupUser)
                .filter(TenantGroupUser.group_id.in_(target_ids), TenantGroupUser.delete_flag == "N")
                .count()
            )
            if expected_member_binding_count != actual_binding_count:
                _raise_scope_changed(session, target_ids, ordered_ids, actual_binding_count)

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
        for target in targets.values():
            delete_by_group(session, tenant_id=target.tenant_id, group_id=target.group_id, actor_id=updated_by)

        return {
            "deleted_group_ids": ordered_ids,
            "deleted_count": deleted_count,
            "unbound_member_count": unbound_member_count,
        }


def _raise_scope_changed(
    session,
    target_ids: List[int],
    ordered_ids: List[int],
    binding_count: Optional[int] = None,
) -> None:
    """Refuse a cascade whose collected scope differs from the one the caller confirmed.

    The payload mirrors the delete-rejection style: a machine-readable reason plus
    the actual group IDs and binding count, so the client can refresh its preview
    and ask for a fresh confirmation instead of treating this as a hard failure.
    """
    if binding_count is None:
        binding_count = (
            session.query(TenantGroupUser)
            .filter(TenantGroupUser.group_id.in_(target_ids), TenantGroupUser.delete_flag == "N")
            .count()
        )
    message = "The deletion scope changed since it was previewed; review the impact and confirm again"
    error = ValidationError(message)
    error.payload = {
        "reason": "SCOPE_CHANGED",
        "group_ids": ordered_ids,
        "member_binding_count": binding_count,
        "message": message,
    }
    raise error


# Caps of the deletion preview's name lists: enough to recognize the impact
# without loading a whole subtree's names into the confirmation dialog.
_PREVIEW_DESCENDANT_NAME_LIMIT = 8
_PREVIEW_MEMBER_SAMPLE_LIMIT = 5


def preview_group_subtree_deletion(group_ids: List[int]) -> Dict[str, Any]:
    """Read-only impact of the cascade delete of the requested roots.

    The subtree is collected exactly like remove_group_subtrees: active roots,
    canonical path prefixes and a de-duplicated union, so a group that is both
    a requested root and another root's descendant is counted once. No lock is
    taken and nothing is written; the execution re-collects under the tenant
    lock, so this preview describes the committed state at read time rather
    than reserving it.

    Returns the counts, the full subtree group ID list (roots included), root
    names and descendant names (capped, shallowest first) plus a bounded sample
    of member bindings with their account emails; the service resolves display
    names from that sample. Only bindings whose user holds an active relationship
    with the group's tenant are sampled, so a historical cross-tenant binding
    contributes to the binding count but never reveals a foreign identity. A
    constant number of queries serves any selection size.
    """
    if not group_ids:
        return {
            "selected_count": 0,
            "descendant_count": 0,
            "member_binding_count": 0,
            "group_ids": [],
            "group_names": [],
            "descendant_names": [],
            "member_sample": [],
        }

    with get_db_session() as session:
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
        root_ids = {root.group_id for root in roots}
        target_ids = list(targets)

        def _order(row: Any) -> tuple:
            return (path_level(row.group_path or f"/{row.group_id}/"), row.group_id)

        descendants = sorted(
            (row for group_id, row in targets.items() if group_id not in root_ids),
            key=_order,
        )
        # Bindings are counted per membership row, exactly the rows the
        # cascade delete unbinds; a user in several groups counts once each.
        member_binding_count = (
            session.query(TenantGroupUser)
            .filter(TenantGroupUser.group_id.in_(target_ids), TenantGroupUser.delete_flag == "N")
            .count()
        )
        # One bounded join names the first bindings. A binding is sampled only
        # when its user holds an active relationship with the group's own tenant
        # (UserTenant), so a historical cross-tenant binding never leaks another
        # tenant's identity into this tenant's preview. The account email is the
        # same username source get_group_users reads; a binding whose account is
        # gone keeps its user ID so the sample never hides a sampled binding.
        sample_rows = (
            session.query(TenantGroupUser.user_id, UserAccount.user_email)
            .join(TenantGroupInfo, TenantGroupInfo.group_id == TenantGroupUser.group_id)
            .join(
                UserTenant,
                and_(
                    UserTenant.user_id == TenantGroupUser.user_id,
                    UserTenant.tenant_id == TenantGroupInfo.tenant_id,
                    UserTenant.delete_flag == "N",
                ),
            )
            .outerjoin(
                UserAccount,
                and_(
                    UserAccount.user_id == TenantGroupUser.user_id,
                    UserAccount.delete_flag == "N",
                ),
            )
            .filter(TenantGroupUser.group_id.in_(target_ids), TenantGroupUser.delete_flag == "N")
            .order_by(TenantGroupUser.group_user_id.asc())
            .limit(_PREVIEW_MEMBER_SAMPLE_LIMIT)
            .all()
        )
        return {
            "selected_count": len(root_ids),
            "descendant_count": len(descendants),
            "member_binding_count": member_binding_count,
            # The whole de-duplicated subtree (roots included), in the same stable
            # order the cascade delete reports, so a client can confirm the exact
            # set of groups and detect a scope change even when counts coincide.
            "group_ids": sorted(
                target_ids,
                key=lambda gid: (path_level(targets[gid].group_path or f"/{gid}/"), gid),
            ),
            "group_names": [root.group_name for root in sorted(roots, key=_order)],
            "descendant_names": [row.group_name for row in descendants[:_PREVIEW_DESCENDANT_NAME_LIMIT]],
            "member_sample": [
                {"user_id": user_id, "username": user_email or ""} for user_id, user_email in sample_rows
            ],
        }


def group_member_limit_error(current_count: int, limit: int) -> TenantResourceLimitError:
    """Build the structured rejection raised when a group cannot take another member."""
    return TenantResourceLimitError(
        f"Group member limit reached: maximum {limit} members per group",
        resource="group_members",
        scope="group",
        limit=limit,
        current_count=current_count,
    )


def add_user_to_group(group_id: int, user_id: str, created_by: Optional[str] = None, db_session=None) -> int:
    """Add one user; MAX_GROUP_MEMBERS is checked inside the tenant advisory lock."""
    limit = get_config_snapshot().get("MAX_GROUP_MEMBERS")
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        # First read only learns the tenant for the lock key.
        group = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.group_id == group_id, TenantGroupInfo.delete_flag == "N")
            .first()
        )
        if group is None:
            raise NotFoundException(f"Group {group_id} not found")
        lock_tenant_groups(session, group.tenant_id)
        # Re-read after the lock: the group may have been deleted while waiting.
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
    """Set the member list to exactly user_ids in one transaction under the tenant lock.

    The limit is judged by the requested list length, so a full group can swap members.
    """
    limit = get_config_snapshot().get("MAX_GROUP_MEMBERS")
    target_user_ids = set(user_ids)
    with get_db_session() as session:
        # First read only learns the tenant for the lock key.
        group = (
            session.query(TenantGroupInfo)
            .filter(TenantGroupInfo.group_id == group_id, TenantGroupInfo.delete_flag == "N")
            .first()
        )
        if group is None:
            raise NotFoundException(f"Group {group_id} not found")
        lock_tenant_groups(session, group.tenant_id)
        # Re-read after the lock: the group may have been deleted while waiting.
        session.refresh(group)
        if group.delete_flag != "N":
            raise NotFoundException(f"Group {group_id} not found")

        # Judge the requested list before any write; a refused list changes nothing.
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
    """Soft delete only the memberships named in user_ids; other members are neither read nor changed."""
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
    """Batch query direct-membership group IDs, using the same join as query_groups_by_users."""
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


def count_subtree_users_by_tenant(tenant_id: str) -> Dict[int, int]:
    """Count distinct members of every group subtree of a tenant in one query.

    Each active membership row is rolled up to every ancestor on its group's
    canonical path, so a user who joined several child groups counts once per
    ancestor. Soft-deleted groups and memberships are excluded by the filters.
    A membership only counts when its user holds an active relationship with this
    tenant (UserTenant.delete_flag='N' and matching tenant_id), the same rule the
    member table (get_group_users) applies per person: a binding left behind after
    the user's tenant relationship was soft-deleted is not a member and is skipped.
    Groups without members are absent from the result; callers default to 0.
    """
    with get_db_session() as session:
        rows = (
            session.query(
                TenantGroupInfo.group_id,
                TenantGroupInfo.group_path,
                TenantGroupUser.user_id,
            )
            .join(TenantGroupUser, TenantGroupUser.group_id == TenantGroupInfo.group_id)
            .join(
                UserTenant,
                and_(
                    UserTenant.user_id == TenantGroupUser.user_id,
                    UserTenant.tenant_id == tenant_id,
                    UserTenant.delete_flag == "N",
                ),
            )
            .filter(
                TenantGroupInfo.tenant_id == tenant_id,
                TenantGroupInfo.delete_flag == "N",
                TenantGroupUser.delete_flag == "N",
            )
            .all()
        )
    users_by_group: Dict[int, Set[str]] = {}
    for group_id, group_path, user_id in rows:
        # A legacy row without a path still counts for its own group.
        for ancestor_id in path_ids(group_path) or [group_id]:
            users_by_group.setdefault(ancestor_id, set()).add(user_id)
    return {group_id: len(users) for group_id, users in users_by_group.items()}


def remove_user_from_all_groups(user_id: str, removed_by: str, *, db_session=None) -> int:
    """
    Remove user from all groups (soft delete)

    Args:
        user_id (str): User ID to remove
        removed_by (str): User who performed the removal

    Returns:
        int: Number of group memberships removed
    """
    with (get_db_session() if db_session is None else get_db_session(db_session)) as session:
        result = (
            session.query(TenantGroupUser)
            .filter(TenantGroupUser.user_id == user_id, TenantGroupUser.delete_flag == "N")
            .update(
                {
                    "delete_flag": "Y",
                    "updated_by": removed_by,
                    "update_time": func.now(),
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
    """Check name uniqueness among active siblings on the caller's session, sharing the tenant lock."""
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
