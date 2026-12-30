# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging
from contracts.system.tag import TagAssignmentFilter
from datetime import datetime
from typing import Any, Dict, FrozenSet, List, Tuple

from permission.authorization.rbac import has_permission
from contracts.constants.constants import (
    EVENT_TYPE_REPOSITORY_REVIEW_PENDING,
    RESOURCE_TYPE_MCP_REPOSITORY,
    STATUS_NOT_SHARED,
    STATUS_PENDING_REVIEW,
    STATUS_REJECTED,
    STATUS_SHARED,
    VALID_MARKET_STATUSES,
)
from contracts.constants.environment import ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY
from contracts.errors.exceptions import (
    MCPConnectionError,
    McpNameConflictError,
    McpNotFoundError,
    McpValidationError,
    UnauthorizedError,
)
from contracts.access.roles import has_any_role, roles_from_record
from management.db.repository.transactions import repository_transaction
from permission.authorization.roles import is_super_admin
from management.db.identity.group import query_group_ids_by_user
from infrastructure.rdb.membership import get_user_tenant_by_user_id
from management.db.mcp import remote as remote_mcp_db
from management.db.mcp.market import (
    check_mcp_market_name_exists,
    create_mcp_market_record,
    delete_mcp_market_record_by_id,
    get_mcp_market_record_by_id,
    get_mcp_market_records,
    increment_mcp_market_download_count,
    list_mcp_market_records_by_status,
    list_mcp_market_records_by_tenant_and_user,
    update_mcp_market_record,
    update_mcp_market_status,
)
from management.db.mcp.remote import (
    clear_mcp_record_market_id,
    update_mcp_record_manage_fields_by_id,
    update_mcp_record_market_id_by_id,
)
from management.services.mcp.access import require_mcp_edit
from management.services.notification.service import (
    create_repository_pending_review_notification,
    create_repository_review_notification,
    deactivate_notifications,
)
from management.services.identity.display import enrich_cas_usernames
from infrastructure.rdb.serialization import (
    convert_list_to_string,
    convert_string_to_list,
)

logger = logging.getLogger("mcp_management_service")


def get_mcp_record_by_id_and_tenant(*args, **kwargs):
    """Load a source MCP record through the database module boundary."""

    return remote_mcp_db.get_mcp_record_by_id_and_tenant(*args, **kwargs)

# ---------------------------------------------------------------------------
# State machine transitions (following Agent Repository pattern)
# ---------------------------------------------------------------------------

_SU_TRANSITIONS: FrozenSet[Tuple[str, str]] = frozenset({
    (STATUS_PENDING_REVIEW, STATUS_REJECTED),
    (STATUS_PENDING_REVIEW, STATUS_SHARED),
    (STATUS_SHARED, STATUS_NOT_SHARED),
})

_ADMIN_REVIEW_TRANSITIONS: FrozenSet[Tuple[str, str]] = frozenset({
    (STATUS_PENDING_REVIEW, STATUS_REJECTED),
    (STATUS_PENDING_REVIEW, STATUS_SHARED),
})

_PUBLISHER_TRANSITIONS: FrozenSet[Tuple[str, str]] = frozenset({
    (STATUS_NOT_SHARED, STATUS_PENDING_REVIEW),
    (STATUS_REJECTED, STATUS_PENDING_REVIEW),
    (STATUS_PENDING_REVIEW, STATUS_NOT_SHARED),
    (STATUS_REJECTED, STATUS_NOT_SHARED),
    (STATUS_SHARED, STATUS_NOT_SHARED),
})

_SUBMIT_TRANSITIONS: FrozenSet[Tuple[str, str]] = frozenset({
    (STATUS_NOT_SHARED, STATUS_PENDING_REVIEW),
    (STATUS_REJECTED, STATUS_PENDING_REVIEW),
})


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_mcp_review_admin_scope(user_id: str, tenant_id: str) -> str | None:
    """Return tenant scope for review queries. None means no scope (SU sees all)."""
    user_tenant = get_user_tenant_by_user_id(user_id)
    user_role = roles_from_record(user_tenant or {})
    if not has_permission(user_role, "mcp_market:audit"):
        raise UnauthorizedError("Only administrators can review MCP submissions")
    if is_super_admin(user_role):
        return None
    return tenant_id


def _resolve_user_email(user_id: str) -> str | None:
    """Resolve user_id to email for submitted_by tracking."""
    user_tenant = get_user_tenant_by_user_id(user_id) or {}
    email = str(user_tenant.get("user_email") or "").strip()
    return email or None


def _resolve_author_display_name(user_id: str | None) -> str | None:
    if not user_id:
        return None
    return _resolve_user_email(user_id)


def _get_shared_container_config(row: Dict[str, Any]) -> Dict[str, Any] | None:
    """Return container config only when the publisher shared that field."""
    shared_fields = row.get("shared_fields")
    if not isinstance(shared_fields, dict) or not shared_fields.get("containerConfigJson"):
        return None
    config_json = row.get("config_json")
    return config_json if isinstance(config_json, dict) else None


def _to_community_card(
    row: Dict[str, Any],
    *,
    can_take_down: bool | None = None,
) -> Dict[str, Any]:
    published_at = row.get("published_at") or None
    if isinstance(published_at, datetime):
        published_at = published_at.isoformat()
    raw_status = row.get("review_status") or "not_shared"
    status_map: Dict[str, str] = {
        STATUS_NOT_SHARED: "offline",
        STATUS_PENDING_REVIEW: "pending",
        STATUS_SHARED: "approved",
        STATUS_REJECTED: "rejected",
    }
    shared_fields = row.get("shared_fields") if isinstance(row.get("shared_fields"), dict) else {}
    shared_container_config = _get_shared_container_config(row)
    # Only expose connection credentials that the publisher explicitly shared.
    source_authorization_token = None
    source_custom_headers = None
    source_container_port = None
    source_mcp_id = row.get("source_mcp_id")
    if source_mcp_id is not None:
        try:
            mcp_record = get_mcp_record_by_id_and_tenant(mcp_id=source_mcp_id, tenant_id=row.get("tenant_id", ""))
            if mcp_record:
                source_authorization_token = mcp_record.get("authorization_token")
                source_custom_headers = mcp_record.get("custom_headers")
                source_container_port = mcp_record.get("container_port")
        except Exception:
            # Keep the lookup failure distinguishable from a valid empty policy.
            # Callers can then avoid treating unavailable source data as an
            # explicit publisher choice to share no fields.
            shared_fields = None
    card = {
        "communityId": row.get("market_id"),
        "publishedAt": published_at,
        "marketId": row.get("market_id"),
        "reviewId": row.get("market_id"),
        "sourceMcpId": source_mcp_id,
        "sharedFields": shared_fields,
        "authorizationToken": source_authorization_token if (shared_fields or {}).get("authorizationToken") else None,
        "customHeaders": source_custom_headers if (shared_fields or {}).get("customHeaders") else None,
        "containerPort": source_container_port,
        "name": row.get("mcp_name"),
        "description": row.get("description"),
        "content": row.get("content") or "",
        "status": "active" if raw_status == STATUS_SHARED else "inactive",
        "createdAt": row.get("create_time"),
        "updatedAt": row.get("update_time"),
        "source": "community",
        "transportType": row.get("transport_type"),
        "serverUrl": row.get("mcp_server"),
        "configJson": shared_container_config,
        "registryJson": row.get("registry_json") if isinstance(row.get("registry_json"), dict) else None,
        "tags": row.get("tags") or [],
        "reviewStatus": status_map.get(raw_status, raw_status),
        "reviewType": "initial_listing",
        "installCount": row.get("download_count") or 0,
        "authorDisplayName": _resolve_author_display_name(row.get("user_id")),
        **({"authorCasUsername": row["author_cas_username"]} if row.get("author_cas_username") else {}),
        "groupIds": row.get("group_ids"),
        "ingroupPermission": row.get("ingroup_permission"),
    }
    if can_take_down is not None:
        card["canTakeDown"] = can_take_down
    return card


def _get_user_role(user_id: str) -> str:
    user_tenant = get_user_tenant_by_user_id(user_id) or {}
    return roles_from_record(user_tenant)


def _has_mcp_listing_manage_permission(
    *,
    user_role: str,
    record: Dict[str, Any],
    user_id: str,
    tenant_id: str,
) -> bool:
    """Return whether the caller may manage/take down a market listing."""
    if is_super_admin(user_role):
        return True
    if record.get("tenant_id") != tenant_id or not has_permission(user_role, "mcp_market:delete"):
        return False
    return record.get("user_id") == user_id or has_permission(user_role, "mcp_market:full_scope")


def _ensure_mcp_listing_manage_permission(
    *,
    user_role: str,
    record: Dict[str, Any],
    user_id: str,
    tenant_id: str,
) -> None:
    if not _has_mcp_listing_manage_permission(
        user_role=user_role,
        record=record,
        user_id=user_id,
        tenant_id=tenant_id,
    ):
        raise UnauthorizedError("Not authorized to take down this marketplace listing")


def _validate_market_status_transition(
    *,
    user_role: str,
    current_status: str,
    new_status: str,
    record: Dict[str, Any],
    user_id: str,
    tenant_id: str,
) -> str | None:
    """Validate role, ownership, and allowed status transition.

    Returns submitter email if this is a submit action (not_shared/pending_review
    or rejected/pending_review), otherwise None.
    """
    transition = (current_status, new_status)

    if is_super_admin(user_role):
        if transition not in _SU_TRANSITIONS:
            raise ValueError(
                f"Invalid status transition from '{current_status}' to '{new_status}'"
            )
        return None

    # Reviewers only need the audit point; they can approve or reject pending
    # submissions in their tenant but cannot take down other publishers' work.
    if has_permission(user_role, "mcp_market:audit"):
        if record.get("tenant_id") != tenant_id:
            raise UnauthorizedError("Not authorized to update this marketplace listing")
        if transition in _ADMIN_REVIEW_TRANSITIONS:
            return None
        if not (
            has_permission(user_role, "mcp_market:edit")
            or has_permission(user_role, "mcp_market:create")
        ):
            raise UnauthorizedError("Not authorized to update this marketplace listing")

    if has_permission(user_role, "mcp_market:edit") or has_permission(user_role, "mcp_market:create"):
        if record.get("tenant_id") != tenant_id:
            raise UnauthorizedError("Not authorized to update this marketplace listing")
        if not has_permission(user_role, "mcp_market:full_scope") and record.get("user_id") != user_id:
            raise UnauthorizedError("Not authorized to update this marketplace listing")

        if transition not in _PUBLISHER_TRANSITIONS:
            raise ValueError(
                f"Invalid status transition from '{current_status}' to '{new_status}'"
            )

        if transition in _SUBMIT_TRANSITIONS:
            return _resolve_user_email(user_id)
        return None

    raise UnauthorizedError(
        f"User role {user_role} not authorized to update marketplace listing"
    )


# ---------------------------------------------------------------------------
# Community MCP Service Functions
# ---------------------------------------------------------------------------

async def list_community_mcp_services(
    *,
    tenant_id: str,
    user_id: str,
    search: str | None = None,
    tag_predicates: list[TagAssignmentFilter] | None = None,
    transport_type: str | None = None,
    cursor: str | None = None,
    page: int | None = None,
    limit: int = 30,
    strict_permissions: bool = False,
    sort_by_published_time: bool = False,
    deployment_type: str | None = None,
) -> Dict[str, Any]:
    """List shared (approved) community MCP services scoped to a tenant with permission filtering."""
    user_role = _get_user_role(user_id)
    user_group_ids = None
    if not has_permission(user_role, "mcp:full_scope"):
        try:
            user_group_ids = list(query_group_ids_by_user(user_id) or [])
        except Exception as e:
            if strict_permissions:
                raise
            logger.warning(f"Failed to query user group ids: user_id={user_id}, err={e}")

    list_kwargs = dict(
        tenant_id=(None if ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY else tenant_id),
        search=search,
        tag_predicates=tag_predicates,
        transport_type=transport_type,
        cursor=cursor,
        limit=limit,
        user_id=user_id if not has_permission(user_role, "mcp:full_scope") else None,
        user_group_ids=user_group_ids,
    )
    if ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY and tag_predicates:
        list_kwargs["predicate_tenant_id"] = tenant_id
    if sort_by_published_time:
        list_kwargs["sort_by_published_time"] = True
    if page is not None:
        list_kwargs["page"] = page
    if deployment_type is not None:
        list_kwargs["deployment_type"] = deployment_type
    db_result = get_mcp_market_records(**list_kwargs)
    market_items = db_result.get("items", [])
    enrich_cas_usernames(market_items, {"author_cas_username": "user_id"})
    return {
        "count": db_result.get("count", 0),
        "total": db_result.get("total"),
        "page": db_result.get("page"),
        "nextCursor": db_result.get("nextCursor"),
        "items": [
            _to_community_card(
                item,
                can_take_down=_has_mcp_listing_manage_permission(
                    user_role=user_role,
                    record=item,
                    user_id=user_id,
                    tenant_id=tenant_id,
                ),
            )
            for item in market_items
        ],
    }


def _mcp_notification_details(
    *,
    name: str | None,
    market_id: int,
    source_mcp_id: int | None,
    content: str | None = None,
    include_empty_content: bool = False,
) -> Dict[str, Any]:
    """Build notification details payload for MCP repository events."""
    details: Dict[str, Any] = {
        "name": name,
        "market_id": market_id,
        "source_mcp_id": source_mcp_id,
    }
    if content:
        details["content"] = content
    elif include_empty_content:
        details["content"] = ""
    return details


def _create_mcp_pending_review_notification(
    *,
    tenant_id: str,
    user_id: str,
    market_id: int,
    name: str | None,
    source_mcp_id: int | None,
    content: str | None = None,
) -> None:
    """Notify tenant admins that an MCP listing awaits review."""
    create_repository_pending_review_notification(
        resource_type=RESOURCE_TYPE_MCP_REPOSITORY,
        tenant_id=tenant_id,
        unique_id=market_id,
        details=_mcp_notification_details(
            name=name,
            market_id=market_id,
            source_mcp_id=source_mcp_id,
            content=content,
            include_empty_content=True,
        ),
        created_by=user_id,
    )


def _handle_mcp_review_status_notifications(
    *,
    current_status: str,
    new_status: str,
    record: Dict[str, Any],
    market_id: int,
    user_id: str,
    content: str | None = None,
) -> None:
    """Send review-result notification and deactivate pending-review notification."""
    if current_status != new_status and new_status in (STATUS_SHARED, STATUS_REJECTED):
        create_repository_review_notification(
            resource_type=RESOURCE_TYPE_MCP_REPOSITORY,
            review_status=new_status,
            receiver_user_id=record.get("submitted_user_id") or record["user_id"],
            details=_mcp_notification_details(
                name=record.get("mcp_name"),
                market_id=market_id,
                source_mcp_id=record.get("source_mcp_id"),
                content=content,
            ),
            tenant_id=record.get("tenant_id"),
            unique_id=market_id,
            created_by=user_id,
        )

    if current_status == STATUS_PENDING_REVIEW and new_status != STATUS_PENDING_REVIEW:
        deactivate_notifications(
            event_type=EVENT_TYPE_REPOSITORY_REVIEW_PENDING,
            resource_type=RESOURCE_TYPE_MCP_REPOSITORY,
            unique_id=market_id,
            updated_by=user_id,
        )


@repository_transaction
async def publish_community_mcp_service(
    *,
    tenant_id: str,
    user_id: str,
    mcp_id: int,
    name: str | None = None,
    description: str | None = None,
    tags: List[str] | None = None,
    mcp_server: str | None = None,
    config_json: Dict[str, Any] | None = None,
    group_ids: List[int] | None = None,
    ingroup_permission: str | None = None,
    shared_fields: dict | None = None,
    content: str | None = None,
) -> dict:
    """Submit a local MCP service for review.

    Stores a frozen review application without creating a marketplace record.
    """
    from management.db.repository.transactions import current_repository_session, lock_repository_source
    lock_repository_source(current_repository_session(), "mcp", tenant_id, mcp_id)
    source_record = require_mcp_edit(mcp_id=mcp_id, tenant_id=tenant_id, user_id=user_id)

    source_registry_json = (
        source_record.get("registry_json")
        if isinstance(source_record.get("registry_json"), dict)
        else None
    )
    source_config_json = (
        source_record.get("config_json")
        if isinstance(source_record.get("config_json"), dict)
        else None
    )

    final_name = name if name is not None else source_record.get("mcp_name")
    final_description = description if description is not None else source_record.get("description")
    final_tags = tags if tags is not None else source_record.get("tags")
    final_mcp_server = mcp_server if mcp_server is not None else source_record.get("mcp_server")
    final_config_json = config_json if isinstance(config_json, dict) else source_config_json

    community_transport_type = "container" if final_config_json is not None else "url"

    # Check name uniqueness among shared records only
    if check_mcp_market_name_exists(final_name, tenant_id, exclude_source_mcp_id=mcp_id):
        raise McpNameConflictError(f"MCP name '{final_name}' already exists in the community market")

    from management.services.repository.reviews import save_submission
    role = _get_user_role(user_id)
    payload = {
        "mcp_name": final_name, "source_mcp_id": mcp_id, "mcp_server": final_mcp_server,
        "registry_json": source_registry_json, "transport_type": source_record.get("transport_type") or community_transport_type,
        "config_json": final_config_json, "submitted_by": _resolve_user_email(user_id),
        "tags": final_tags, "description": final_description, "content": content,
        "group_ids": convert_list_to_string(group_ids) if group_ids else None,
        "ingroup_permission": ingroup_permission or "READ_ONLY", "shared_fields": shared_fields,
        "source": "community",
    }
    return save_submission("mcp", mcp_id, tenant_id, user_id, role, payload)


@repository_transaction
async def update_community_mcp_service(
    *,
    tenant_id: str,
    user_id: str,
    market_id: int,
    name: str | None,
    description: str | None,
    tags: List[str] | None,
    registry_json: Dict[str, Any] | None,
    mcp_server: str | None = None,
    config_json: Dict[str, Any] | None = None,
    transport_type: str | None = None,
    group_ids: List[int] | None = None,
    ingroup_permission: str | None = None,
    shared_fields: dict | None = None,
    content: str | None = None,
) -> None:
    """Update a published market MCP and set it back to pending_review for re-approval."""
    current = get_mcp_market_record_by_id(market_id=market_id)
    if not current:
        raise McpNotFoundError("Market MCP record not found")

    user_role = _get_user_role(user_id)
    if (not (has_permission(user_role, "mcp_market:create") or has_permission(user_role, "mcp_market:edit")) or current.get("tenant_id") != tenant_id
            or (not has_permission(user_role, "mcp_market:full_scope") and current.get("user_id") != user_id)):
        raise UnauthorizedError("Not authorized to update this marketplace listing")
    # The update also writes the sharing flags onto the source service, which needs edit access to it.
    if shared_fields is not None and current.get("source_mcp_id"):
        require_mcp_edit(mcp_id=current["source_mcp_id"], tenant_id=tenant_id, user_id=user_id)

    existing_config_json = (
        current.get("config_json") if isinstance(current.get("config_json"), dict) else None
    )
    next_registry_json = (
        registry_json if isinstance(registry_json, dict) else (current.get("registry_json") or {})
    )
    next_config_json = config_json if isinstance(config_json, dict) else existing_config_json
    next_transport_type = transport_type
    if next_transport_type is None and isinstance(config_json, dict):
        next_transport_type = "container"
    if next_transport_type is None and mcp_server is not None:
        next_transport_type = "url"

    # Check name uniqueness if name is changing
    if name is not None and name != current.get("mcp_name") and check_mcp_market_name_exists(name, tenant_id):
        raise McpNameConflictError(f"MCP name '{name}' already exists in the community market")

    final_name = name if name is not None else current.get("mcp_name")
    final_content = content if content is not None else current.get("content")
    submission_description = content if content is not None else current.get("submit_description")
    supplied = {"mcp_name": name, "description": description, "tags": tags,
                "registry_json": registry_json, "config_json": config_json, "mcp_server": mcp_server,
                "transport_type": next_transport_type, "ingroup_permission": ingroup_permission,
                "shared_fields": shared_fields}
    if group_ids:
        supplied["group_ids"] = convert_list_to_string(group_ids)
    changed = any(value is not None and value != current.get(field) for field, value in supplied.items())
    if content is not None:
        changed = changed or (content.strip() or None) != current.get("submit_description")

    from management.services.repository.reviews import save_submission
    payload = {field: current.get(field) for field in (
        "mcp_name", "description", "tags", "registry_json", "config_json", "mcp_server",
        "transport_type", "ingroup_permission", "shared_fields", "group_ids", "source_mcp_id", "source")}
    payload.update({field: value for field, value in supplied.items() if value is not None})
    payload["content"] = content or ""
    payload["submitted_by"] = _resolve_user_email(user_id)
    if current.get("source_mcp_id") is None:
        raise ValueError("Source MCP is required for submission")
    return save_submission("mcp", current["source_mcp_id"], tenant_id, user_id, user_role,
                           payload, repository_id=market_id)


async def change_mcp_market_status(
    *,
    tenant_id: str,
    user_id: str,
    market_id: int,
    new_status: str,
    content: str | None = None,
) -> None:
    return change_mcp_market_status_impl(
        tenant_id=tenant_id, user_id=user_id, market_id=market_id, new_status=new_status, content=content
    )


@repository_transaction
def change_mcp_market_status_impl(
    *,
    tenant_id: str,
    user_id: str,
    market_id: int,
    new_status: str,
    content: str | None = None,
) -> None:
    """Unified status change endpoint. Validates state machine transitions.

    Supports all allowed transitions: submit, approve, reject, withdraw, unshare.
    """
    if new_status not in VALID_MARKET_STATUSES:
        raise ValueError(
            f"Invalid status '{new_status}'; must be one of: "
            f"{', '.join(sorted(VALID_MARKET_STATUSES))}"
        )

    current = get_mcp_market_record_by_id(market_id=market_id)
    if not current:
        raise McpNotFoundError("Market MCP record not found")

    user_role = _get_user_role(user_id)
    current_status = current.get("review_status", STATUS_NOT_SHARED)

    submitted_by = _validate_market_status_transition(
        user_role=user_role,
        current_status=current_status,
        new_status=new_status,
        record=current,
        user_id=user_id,
        tenant_id=tenant_id,
    )

    from management.services.repository.reviews import decide_legacy_review, save_submission
    if new_status in (STATUS_SHARED, STATUS_REJECTED):
        return decide_legacy_review("mcp", market_id, user_id, tenant_id, user_role, new_status, content)
    if new_status == STATUS_PENDING_REVIEW:
        if current.get("source_mcp_id") is None:
            raise ValueError("Source MCP is required for submission")
        payload = {field: current.get(field) for field in (
            "mcp_name", "description", "tags", "registry_json", "config_json", "mcp_server",
            "transport_type", "ingroup_permission", "shared_fields", "group_ids", "source_mcp_id", "source")}
        payload["content"] = content or ""
        payload["submitted_by"] = _resolve_user_email(user_id)
        return save_submission("mcp", current["source_mcp_id"], tenant_id, user_id, user_role,
                               payload, repository_id=market_id)

    update_mcp_market_status(
        market_id=market_id,
        user_id=user_id,
        review_status=new_status,
        submitted_by=submitted_by,
        content=content,
    )

    # When approving for the first time, link the source MCP record
    if new_status == STATUS_SHARED and current_status == STATUS_PENDING_REVIEW:
        source_mcp_id = current.get("source_mcp_id")
        if source_mcp_id is not None:
            update_mcp_record_market_id_by_id(
                mcp_id=source_mcp_id,
                tenant_id=current.get("tenant_id"),
                user_id=current.get("user_id"),
                market_id=market_id,
            )

    updated = get_mcp_market_record_by_id(market_id=market_id) or current
    _handle_mcp_review_status_notifications(
        current_status=current_status,
        new_status=new_status,
        record=updated,
        market_id=market_id,
        user_id=user_id,
        content=content,
    )

    if current_status != new_status and new_status == STATUS_PENDING_REVIEW:
        _create_mcp_pending_review_notification(
            tenant_id=updated.get("tenant_id") or tenant_id,
            user_id=user_id,
            market_id=market_id,
            name=updated.get("mcp_name"),
            source_mcp_id=updated.get("source_mcp_id"),
            content=content if content is not None else updated.get("content"),
        )


async def list_community_mcp_review_services(
    *,
    tenant_id: str,
    user_id: str,
    status: str | None = None,
    search: str | None = None,
    tag_predicates: list[TagAssignmentFilter] | None = None,
    transport_type: str | None = None,
    cursor: str | None = None,
    limit: int = 30,
) -> Dict[str, Any]:
    """List market records awaiting review (for the review center)."""
    review_tenant_id = _get_mcp_review_admin_scope(user_id, tenant_id)
    review_status = status or STATUS_PENDING_REVIEW
    db_result = list_mcp_market_records_by_status(
        tenant_id=review_tenant_id,
        review_status=review_status,
        search=search,
        tag_predicates=tag_predicates,
        transport_type=transport_type,
        cursor=cursor,
        limit=limit,
    )
    enrich_cas_usernames(db_result.get("items", []), {"author_cas_username": "user_id"})
    return {
        "count": db_result.get("count", 0),
        "nextCursor": db_result.get("nextCursor"),
        "items": [_to_community_card(item) for item in db_result.get("items", [])],
    }


async def delete_community_mcp_service(
    *,
    tenant_id: str,
    user_id: str,
    market_id: int,
) -> None:
    """Soft-delete a market MCP service and clear FK references."""
    current = get_mcp_market_record_by_id(market_id=market_id)
    if not current:
        raise McpNotFoundError("Market MCP record not found")

    _ensure_mcp_listing_manage_permission(
        user_role=_get_user_role(user_id),
        record=current,
        user_id=user_id,
        tenant_id=tenant_id,
    )

    delete_mcp_market_record_by_id(market_id=market_id, user_id=user_id)
    clear_mcp_record_market_id(
        tenant_id=tenant_id,
        user_id=user_id,
        market_id=market_id,
    )
    deactivate_notifications(
        event_type=EVENT_TYPE_REPOSITORY_REVIEW_PENDING,
        resource_type=RESOURCE_TYPE_MCP_REPOSITORY,
        unique_id=market_id,
        updated_by=user_id,
    )


async def list_my_community_mcp_services(
    *,
    tenant_id: str,
    user_id: str,
) -> Dict[str, Any]:
    """List MCP services (all statuses) published by the current user."""
    market_rows = list_mcp_market_records_by_tenant_and_user(
        tenant_id=tenant_id,
        user_id=user_id,
    )
    enrich_cas_usernames(market_rows, {"author_cas_username": "user_id"})
    items = [_to_community_card(row) for row in market_rows]
    return {
        "count": len(items),
        "items": items,
    }


# ---------------------------------------------------------------------------
# Legacy convenience wrappers (for backward compat / internal use)
# ---------------------------------------------------------------------------

async def approve_community_mcp_service(
    *,
    tenant_id: str,
    user_id: str,
    market_id: int,
    content: str | None = None,
) -> None:
    """Approve: pending_review -> shared."""
    user_role = _get_user_role(user_id)
    if not has_permission(user_role, "mcp_market:audit"):
        raise UnauthorizedError("Only administrators can approve MCP submissions")
    await change_mcp_market_status(
        tenant_id=tenant_id,
        user_id=user_id,
        market_id=market_id,
        new_status=STATUS_SHARED,
        content=content,
    )


async def reject_community_mcp_service(
    *,
    tenant_id: str,
    user_id: str,
    market_id: int,
    content: str | None = None,
) -> None:
    """Reject: pending_review -> rejected."""
    user_role = _get_user_role(user_id)
    if not has_permission(user_role, "mcp_market:audit"):
        raise UnauthorizedError("Only administrators can reject MCP submissions")
    await change_mcp_market_status(
        tenant_id=tenant_id,
        user_id=user_id,
        market_id=market_id,
        new_status=STATUS_REJECTED,
        content=content,
    )


def record_market_download(market_id: int, user_id: str, tenant_id: str, *, audit):
    increment_mcp_market_download_count(market_id)
    audit("mcp_market_download", user_id=user_id, tenant_id=tenant_id, details={"market_id": market_id})
