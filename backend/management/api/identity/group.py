# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Group management API endpoints
"""

import logging
from http import HTTPStatus
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from starlette.responses import JSONResponse

from contracts.access.identity import GroupCreateRequest, GroupUpdateRequest, GroupUserRequest, GroupListRequest, GroupTreeRequest, GroupMoveRequest, SetDefaultGroupRequest, GroupMembersUpdateRequest, GroupMembersBatchRemoveRequest, GroupBatchDeleteRequest, GroupDeleteImpactRequest, GroupBatchMoveRequest
from contracts.errors.exceptions import NotFoundException, TenantResourceLimitError, UnauthorizedError, ValidationError, tenant_resource_limit_error_payload
from permission.authentication.session import authenticate, get_current_user_id
from contracts.errors.exceptions import ForbiddenError
from management.utils.managed_read import managed_read
from web.server.security_audit import record_security_event
from management.services.identity.groups import (
    create_group, get_group_info, update_group, delete_group, move_group,
    add_user_to_single_group, remove_user_from_single_group, get_group_users,
    add_user_to_groups, get_tenant_default_group_id, set_tenant_default_group_id,
    get_groups_by_tenant, get_group_tree, update_group_members,
    batch_delete_groups, batch_move_groups, remove_group_members,
    preview_groups_deletion
)
from management.services.identity.tenants import get_tenant_info
from permission.authorization.models import CurrentUser
from permission.authorization.tenant_scope import resolve_tenant_scope

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/groups", tags=["groups"])


@router.post("", response_model=None)
async def create_group_endpoint(
    request: GroupCreateRequest, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Create a new group

    Args:
        request: Group creation request
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Created group information
    """
    try:
        # Get current user ID from token
        user_id, operator_tenant_id = get_current_user_id(authorization)

        # Create group
        group_info = create_group(
            tenant_id=request.tenant_id,
            group_name=request.group_name,
            group_description=request.group_description,
            user_id=user_id,
            parent_group_id=request.parent_group_id,
            user_ids=request.user_ids,
        )

        logger.info(f"Created group '{request.group_name}' in tenant {request.tenant_id} by user {user_id}")

        record_security_event(
            "group_create",
            request=http_request,
            user_id=user_id,
            tenant_id=operator_tenant_id,
            details={"tenant_id": request.tenant_id, "group_name": request.group_name},
        )
        return JSONResponse(
            status_code=HTTPStatus.CREATED, content={"message": "Group created successfully", "data": group_info}
        )

    except ForbiddenError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc)) from exc
    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized group creation attempt: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except NotFoundException as exc:
        logger.warning(f"Group creation target not found: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except TenantResourceLimitError as exc:
        logger.warning("Group creation rejected by resource limit: %s", exc)
        return JSONResponse(
            status_code=HTTPStatus.TOO_MANY_REQUESTS,
            content=tenant_resource_limit_error_payload(exc),
        )
    except ValidationError as exc:
        logger.warning(f"Group creation validation error: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error during group creation: {str(exc)}", exc_info=True)
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to create group")


@router.post("/batch/delete")
async def batch_delete_groups_endpoint(
    request: GroupBatchDeleteRequest, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Delete several groups at once, cascading into their active subtrees.

    Args:
        request: Group IDs to delete
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Removed group IDs and unbound membership count
    """
    try:
        # Get current user ID from token
        user_id, operator_tenant_id = get_current_user_id(authorization)

        result = batch_delete_groups(
            group_ids=request.group_ids,
            user_id=user_id,
            expected_group_ids=request.expected_group_ids,
            expected_member_binding_count=request.expected_member_binding_count,
        )

        logger.info(f"Batch deleted {result['deleted_count']} groups by user {user_id}")

        record_security_event(
            "group_batch_delete",
            request=http_request,
            user_id=user_id,
            tenant_id=operator_tenant_id,
            details={
                "requested_count": result["requested_count"],
                "deleted_count": result["deleted_count"],
                "unbound_member_count": result["unbound_member_count"],
                "group_ids": request.group_ids[:20],
            },
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "Groups deleted successfully", "data": result})

    except NotFoundException as exc:
        logger.warning(f"Groups not found for batch deletion: {request.group_ids}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except ValidationError as exc:
        logger.warning(f"Batch group deletion validation error: {str(exc)}")
        payload = getattr(exc, "payload", None)
        if isinstance(payload, dict):
            # A confirmed scope that changed under the tenant lock is a conflict,
            # not a bad request: the client refreshes its preview and re-confirms.
            if payload.get("reason") == "SCOPE_CHANGED":
                return JSONResponse(status_code=HTTPStatus.CONFLICT, content=payload)
            return JSONResponse(status_code=HTTPStatus.BAD_REQUEST, content=payload)
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized batch group deletion attempt: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error during batch group deletion: {str(exc)}", exc_info=True)
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to delete groups")


@router.post("/delete-impact")
async def preview_group_deletion_endpoint(
    request: GroupDeleteImpactRequest, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Preview the cascade impact of deleting several groups, without deleting.

    Read-only: the server counts the whole active subtrees and their member
    bindings so a confirmation dialog shows the authoritative impact instead
    of a local estimate. No security event is recorded for a preview.

    Args:
        request: Group IDs whose deletion impact is previewed
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Selected/descendant group counts, member binding count
            and bounded name samples
    """
    try:
        # Get current user ID from token
        user_id, _operator_tenant_id = get_current_user_id(authorization)

        result = preview_groups_deletion(group_ids=request.group_ids, user_id=user_id)

        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"message": "Group deletion impact retrieved successfully", "data": result},
        )

    except NotFoundException as exc:
        logger.warning(f"Groups not found for deletion preview: {request.group_ids}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except ValidationError as exc:
        logger.warning(f"Group deletion preview validation error: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized group deletion preview attempt: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error during group deletion preview: {str(exc)}", exc_info=True)
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to preview group deletion")


@router.put("/batch/parent")
async def batch_move_groups_endpoint(
    request: GroupBatchMoveRequest, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Move several groups under one new parent.

    Args:
        request: Group IDs and the new parent group ID (null moves to top level)
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Per-group moved results and rejections
    """
    try:
        # Get current user ID from token
        user_id, operator_tenant_id = get_current_user_id(authorization)

        result = batch_move_groups(
            group_ids=request.group_ids, new_parent_id=request.parent_group_id, user_id=user_id
        )

        logger.info(f"Batch moved {result['moved_count']} groups by user {user_id}")

        record_security_event(
            "group_batch_move",
            request=http_request,
            user_id=user_id,
            tenant_id=operator_tenant_id,
            details={
                "parent_group_id": request.parent_group_id,
                "moved_count": result["moved_count"],
                "failed_count": result["failed_count"],
                "group_ids": request.group_ids[:20],
            },
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "Groups moved successfully", "data": result})

    except NotFoundException as exc:
        logger.warning(f"Groups not found for batch move: {request.group_ids}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except ValidationError as exc:
        logger.warning(f"Batch group move validation error: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized batch group move attempt: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except Exception as exc:
        # The service leaves anything that is not a rejection of one group to
        # this handler, so the traceback is what identifies the real cause.
        logger.error(f"Unexpected error during batch group move: {str(exc)}", exc_info=True)
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to move groups")


@router.get("/{group_id}")
async def get_group_endpoint(group_id: int) -> JSONResponse:
    """
    Get group information by group ID

    Args:
        group_id: Group identifier
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Group information
    """
    try:
        # Get group info
        group_info = get_group_info(group_id)

        if not group_info:
            raise NotFoundException(f"Group {group_id} not found")

        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Group retrieved successfully", "data": group_info}
        )

    except NotFoundException as exc:
        logger.warning(f"Group not found: {group_id}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error retrieving group {group_id}: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to retrieve group")


@router.post("/list")
@managed_read
def get_groups_endpoint(
    request: GroupListRequest,
    current_user: CurrentUser = Depends(authenticate),
) -> JSONResponse:
    """
    Search groups for a specific tenant with pagination

    Args:
        request: Group search request with tenant_id, optional page, and page_size.
                If page and page_size are not provided, returns all data.

    Returns:
        JSONResponse: List of groups for the tenant (paginated or all)
    """
    resolve_tenant_scope(current_user, request.tenant_id)
    try:
        get_tenant_info(request.tenant_id)
        # Get groups under given tenant with pagination and sorting
        group_kwargs = {
            "tenant_id": request.tenant_id,
            "page": request.page,
            "page_size": request.page_size,
            "sort_by": request.sort_by,
            "sort_order": request.sort_order,
        }
        if request.search:
            group_kwargs["search"] = request.search
        result = get_groups_by_tenant(**group_kwargs)

        # Build response content
        content = {"message": "Groups retrieved successfully", "data": result["groups"], "total": result["total"]}

        # Add pagination info only if pagination was used
        if request.page is not None and request.page_size is not None:
            content["pagination"] = {
                "page": request.page,
                "page_size": request.page_size,
                "total": result["total"],
                "total_pages": (result["total"] + request.page_size - 1) // request.page_size,
            }

        return JSONResponse(status_code=HTTPStatus.OK, content=content)

    except NotFoundException as exc:
        logger.warning(f"Tenant not found: {request.tenant_id}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error retrieving groups: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to retrieve groups")


@router.post("/tree")
@managed_read
def get_group_tree_endpoint(
    request: GroupTreeRequest,
    current_user: CurrentUser = Depends(authenticate),
) -> JSONResponse:
    """
    Get the full group tree of a tenant as a flat list ordered by creation time.

    Any authenticated role may read the tree; tenant selection is limited to
    the caller's tenant unless the caller is SU (resolve_tenant_scope).

    Args:
        request: Group tree request with tenant_id

    Returns:
        JSONResponse: Flat group rows with parent_group_id, group_path, user_count
            and subtree_user_count
    """
    resolve_tenant_scope(current_user, request.tenant_id)
    try:
        get_tenant_info(request.tenant_id)
        groups = get_group_tree(request.tenant_id)
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"message": "Group tree retrieved successfully", "data": groups, "total": len(groups)},
        )

    except NotFoundException as exc:
        logger.warning(f"Tenant not found: {request.tenant_id}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error retrieving group tree: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to retrieve group tree")


@router.put("/{group_id}")
async def update_group_endpoint(
    group_id: int, request: GroupUpdateRequest, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Update group information

    Args:
        group_id: Group identifier
        request: Group update request
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Success status
    """
    try:
        # Get current user ID from token
        user_id, operator_tenant_id = get_current_user_id(authorization)

        # Prepare updates dict
        updates = {}
        if request.group_name is not None:
            updates["group_name"] = request.group_name
        if request.group_description is not None:
            updates["group_description"] = request.group_description

        if not updates:
            raise ValidationError("No valid fields provided for update")

        # Update group
        success = update_group(group_id=group_id, updates=updates, user_id=user_id)

        if not success:
            raise ValidationError("Failed to update group")

        logger.info(f"Updated group {group_id} by user {user_id}")

        record_security_event(
            "group_update",
            request=http_request,
            user_id=user_id,
            tenant_id=operator_tenant_id,
            details={"group_id": group_id, "updated_fields": sorted(updates)},
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "Group updated successfully"})

    except NotFoundException as exc:
        logger.warning(f"Group not found for update: {group_id}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except ValidationError as exc:
        logger.warning(f"Group update validation error: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized group update attempt: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error during group update: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to update group")


@router.put("/{group_id}/parent")
async def move_group_endpoint(
    group_id: int, request: GroupMoveRequest, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Move a group under a new parent; explicit null moves it to top level.

    Args:
        group_id: Group identifier
        request: Group move request with required nullable parent_group_id
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Move result with group_id, parent_group_id, group_path, updated_count
    """
    try:
        # Get current user ID from token
        user_id, operator_tenant_id = get_current_user_id(authorization)

        # Move group and its active subtree
        result = move_group(group_id=group_id, new_parent_id=request.parent_group_id, user_id=user_id)

        logger.info(f"Moved group {group_id} under parent {request.parent_group_id} by user {user_id}")

        record_security_event(
            "group_move",
            request=http_request,
            user_id=user_id,
            tenant_id=operator_tenant_id,
            details={"group_id": group_id, "parent_group_id": request.parent_group_id},
        )
        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Group moved successfully", "data": result}
        )

    except NotFoundException as exc:
        logger.warning(f"Group or parent not found for move: {group_id}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except ValidationError as exc:
        logger.warning(f"Group move validation error: {str(exc)}")
        if hasattr(exc, "payload"):
            return JSONResponse(status_code=HTTPStatus.BAD_REQUEST, content=exc.payload)
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized group move attempt: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error during group move: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to move group")


@router.delete("/{group_id}")
async def delete_group_endpoint(
    group_id: int, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Delete group

    Args:
        group_id: Group identifier
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Success status
    """
    try:
        # Get current user ID from token
        user_id, operator_tenant_id = get_current_user_id(authorization)

        # Delete group
        success = delete_group(group_id=group_id, user_id=user_id)

        if not success:
            raise ValidationError("Failed to delete group")

        logger.info(f"Deleted group {group_id} by user {user_id}")

        record_security_event(
            "group_delete",
            request=http_request,
            user_id=user_id,
            tenant_id=operator_tenant_id,
            details={"group_id": group_id},
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "Group deleted successfully"})

    except NotFoundException as exc:
        logger.warning(f"Group not found for deletion: {group_id}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except ValidationError as exc:
        logger.warning(f"Group deletion validation error: {str(exc)}")
        if hasattr(exc, "payload"):
            return JSONResponse(status_code=HTTPStatus.BAD_REQUEST, content=exc.payload)
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized group deletion attempt: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error during group deletion: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to delete group")


@router.post("/{group_id}/members")
async def add_user_to_group_endpoint(
    group_id: int, request: GroupUserRequest, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Add user to group

    Args:
        group_id: Group identifier
        request: User addition request containing user_id
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Group membership result
    """
    try:
        # Validate request - only user_id should be provided in body
        if request.group_ids is not None:
            raise ValidationError("group_ids should not be provided for single group operation")

        # Get current user ID from token
        current_user_id, operator_tenant_id = get_current_user_id(authorization)

        # Add user to group
        result = add_user_to_single_group(group_id=group_id, user_id=request.user_id, current_user_id=current_user_id)

        logger.info(f"Added user {request.user_id} to group {group_id} by user {current_user_id}")

        record_security_event(
            "group_member_add",
            request=http_request,
            user_id=current_user_id,
            tenant_id=operator_tenant_id,
            details={"target_user_id": request.user_id, "group_id": group_id},
        )
        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "User added to group successfully", "data": result}
        )

    except NotFoundException as exc:
        logger.warning(f"Group or user not found: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except TenantResourceLimitError as exc:
        logger.warning("Group member limit reached while adding a member: %s", exc)
        return JSONResponse(
            status_code=HTTPStatus.TOO_MANY_REQUESTS,
            content=tenant_resource_limit_error_payload(exc),
        )
    except ValidationError as exc:
        logger.warning(f"Group membership validation error: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized group membership modification: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error adding user to group: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to add user to group")


@router.delete("/{group_id}/members/{user_id}")
async def remove_user_from_group_endpoint(
    group_id: int, user_id: str, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Remove user from group

    Args:
        group_id: Group identifier
        user_id: User identifier
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Success status
    """
    try:
        # Get current user ID from token
        current_user_id, operator_tenant_id = get_current_user_id(authorization)

        # Remove user from group
        success = remove_user_from_single_group(group_id=group_id, user_id=user_id, current_user_id=current_user_id)

        if not success:
            raise ValidationError("Failed to remove user from group")

        logger.info(f"Removed user {user_id} from group {group_id} by user {current_user_id}")

        record_security_event(
            "group_member_remove",
            request=http_request,
            user_id=current_user_id,
            tenant_id=operator_tenant_id,
            details={"target_user_id": user_id, "group_id": group_id},
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "User removed from group successfully"})

    except NotFoundException as exc:
        logger.warning(f"Group or user not found: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except ValidationError as exc:
        logger.warning(f"Group membership removal validation error: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized group membership modification: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error removing user from group: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to remove user from group")


@router.get("/{group_id}/members")
async def get_group_users_endpoint(
    group_id: int,
    current_user: CurrentUser = Depends(authenticate),
) -> JSONResponse:
    """
    Get all users in a group

    Args:
        group_id: Group identifier
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: List of group users
    """
    authorized_tenant = resolve_tenant_scope(current_user, allow_all_tenants=True)
    try:
        users = get_group_users(group_id, tenant_id=authorized_tenant) if authorized_tenant else get_group_users(group_id)

        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Group users retrieved successfully", "data": users}
        )

    except NotFoundException as exc:
        logger.warning(f"Group not found: {group_id}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error retrieving group users: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to retrieve group users")


@router.put("/{group_id}/members")
async def update_group_members_endpoint(
    group_id: int,
    request: GroupMembersUpdateRequest,
    http_request: Request,
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    """
    Update group members by setting the exact list of users.

    Args:
        group_id: Group identifier
        request: Request containing the list of user IDs to set as group members
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Update results with counts
    """
    try:
        # Get current user ID from token
        current_user_id, operator_tenant_id = get_current_user_id(authorization)

        # Update group members
        result = update_group_members(group_id=group_id, user_ids=request.user_ids, current_user_id=current_user_id)

        logger.info(f"Updated group {group_id} members by user {current_user_id}: {result}")

        record_security_event(
            "group_member_update",
            request=http_request,
            user_id=current_user_id,
            tenant_id=operator_tenant_id,
            details={"group_id": group_id, "user_count": len(request.user_ids), "user_ids": request.user_ids[:20]},
        )
        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Group members updated successfully", "data": result}
        )

    except NotFoundException as exc:
        logger.warning(f"Group not found for member update: {group_id}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except TenantResourceLimitError as exc:
        logger.warning("Group member limit reached while setting members: %s", exc)
        return JSONResponse(
            status_code=HTTPStatus.TOO_MANY_REQUESTS,
            content=tenant_resource_limit_error_payload(exc),
        )
    except ValidationError as exc:
        logger.warning(f"Group members update validation error: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized group members update attempt: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error during group members update: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to update group members")


@router.post("/{group_id}/members/batch/delete")
async def remove_group_members_endpoint(
    group_id: int,
    request: GroupMembersBatchRemoveRequest,
    http_request: Request,
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    """
    Remove the selected members of a group in one call.

    Unlike the member update above, the request names only the users to
    remove. Memberships that are not named stay as they are, so a member
    added or removed by someone else while the caller was deciding is neither
    dropped nor restored.

    Args:
        group_id: Group identifier
        request: Request containing the user IDs to remove
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Removed membership count and the number of users requested
    """
    try:
        # Get current user ID from token
        current_user_id, operator_tenant_id = get_current_user_id(authorization)

        # Remove the selected members only
        result = remove_group_members(
            group_id=group_id, user_ids=request.user_ids, current_user_id=current_user_id
        )

        logger.info(f"Removed {result['removed_count']} selected members of group {group_id} by user {current_user_id}")

        record_security_event(
            "group_member_batch_remove",
            request=http_request,
            user_id=current_user_id,
            tenant_id=operator_tenant_id,
            details={
                "group_id": group_id,
                "requested_count": result["requested_count"],
                "removed_count": result["removed_count"],
                "user_ids": request.user_ids[:20],
            },
        )
        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Group members removed successfully", "data": result}
        )

    except NotFoundException as exc:
        logger.warning(f"Group not found for batch member removal: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except ValidationError as exc:
        logger.warning(f"Batch member removal validation error: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized batch member removal attempt: {str(exc)}")
        # A signed-in caller without the required role keeps their session:
        # 401 would make the frontend treat it as expired.
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error during batch member removal: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to remove group members")


@router.post("/members/batch")
async def add_user_to_groups_endpoint(
    request: GroupUserRequest, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Add user to multiple groups (batch operation)

    Args:
        request: Batch user addition request containing user_id and group_ids
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Batch operation results
    """
    try:
        # Validate request for batch operation
        if request.group_ids is None or len(request.group_ids) == 0:
            raise ValidationError("group_ids is required for batch operations")

        # Get current user ID from token
        current_user_id, operator_tenant_id = get_current_user_id(authorization)

        # Add user to multiple groups
        results = add_user_to_groups(
            user_id=request.user_id, group_ids=request.group_ids, current_user_id=current_user_id
        )

        logger.info(f"Batch added user {request.user_id} to {len(request.group_ids)} groups by user {current_user_id}")

        record_security_event(
            "group_member_batch_add",
            request=http_request,
            user_id=current_user_id,
            tenant_id=operator_tenant_id,
            details={
                "target_user_id": request.user_id,
                "group_count": len(request.group_ids),
                "group_ids": request.group_ids[:20],
            },
        )
        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Batch user addition completed", "data": results}
        )

    except ValidationError as exc:
        logger.warning(f"Batch user addition validation error: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized batch group membership modification: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error in batch user addition: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to add user to groups")


@router.get("/tenants/{tenant_id}/default")
async def get_tenant_default_group_endpoint(tenant_id: str) -> JSONResponse:
    """
    Get tenant's default group ID

    Args:
        tenant_id: Tenant identifier
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Default group ID
    """
    try:
        # Get default group ID
        default_group_id = get_tenant_default_group_id(tenant_id)

        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Default group ID retrieved successfully",
                "data": {"tenant_id": tenant_id, "default_group_id": default_group_id},
            },
        )

    except Exception as exc:
        logger.error(f"Unexpected error retrieving default group for tenant {tenant_id}: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to retrieve default group")


@router.put("/tenants/{tenant_id}/default")
async def set_tenant_default_group_endpoint(
    tenant_id: str, request: SetDefaultGroupRequest, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """
    Set tenant's default group ID

    Args:
        tenant_id: Tenant identifier
        request: Request containing the default group ID to set
        authorization: Bearer token for authentication

    Returns:
        JSONResponse: Success status
    """
    try:
        # Get current user ID from token
        user_id, operator_tenant_id = get_current_user_id(authorization)

        # Set default group ID
        success = set_tenant_default_group_id(
            tenant_id=tenant_id, group_id=request.default_group_id, updated_by=user_id
        )

        if not success:
            raise ValidationError("Failed to set default group")

        logger.info(f"Set default group {request.default_group_id} for tenant {tenant_id} by user {user_id}")

        record_security_event(
            "group_default_set",
            request=http_request,
            user_id=user_id,
            tenant_id=operator_tenant_id,
            details={"tenant_id": tenant_id, "default_group_id": request.default_group_id},
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Default group set successfully",
                "data": {"tenant_id": tenant_id, "default_group_id": request.default_group_id},
            },
        )

    except NotFoundException as exc:
        logger.warning(f"Tenant or group not found: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc))
    except ValidationError as exc:
        logger.warning(f"Validation error setting default group: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc))
    except UnauthorizedError as exc:
        logger.warning(f"Unauthorized attempt to set default group: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except Exception as exc:
        logger.error(f"Unexpected error setting default group for tenant {tenant_id}: {str(exc)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to set default group")
