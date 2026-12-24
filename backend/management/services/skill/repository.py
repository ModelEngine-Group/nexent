# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import base64
import json
import logging
import math
import re
from typing import Any, Dict, FrozenSet, List, Optional, Tuple
from management.db.repository.transactions import repository_transaction

from sqlalchemy.orm import Session

from permission.authorization.rbac import has_permission
from contracts.constants.constants import (
    EVENT_TYPE_REPOSITORY_REVIEW_PENDING,
    LANGUAGE,
    OWNERSHIP_ALL,
    OWNERSHIP_CREATED,
    OWNERSHIP_OTHERS,
    PERMISSION_PRIVATE,
    RESOURCE_TYPE_SKILL_REPOSITORY,
    STATUS_NOT_SHARED,
    STATUS_PENDING_REVIEW,
    STATUS_REJECTED,
    STATUS_SHARED,
    VALID_OWNERSHIP_FILTERS,
    VALID_REPOSITORY_STATUSES,
)
from contracts.constants.environment import ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY
from contracts.errors.exceptions import (
    ForbiddenError,
    SkillDuplicateError,
    SkillException,
)
from contracts.access.roles import roles_from_record
from permission.authorization.roles import is_super_admin
from infrastructure.rdb.client import get_db_session
from management.db.identity.user_tenant import get_user_email_map
from infrastructure.rdb.membership import get_user_tenant_by_user_id
from management.db.skill.catalog import (
    count_skill_repository_agent_references,
    get_skill_repository_by_id_and_publisher,
    increment_skill_repository_downloads,
    list_skill_repository_by_skill_ids,
    list_skill_repository_skill_refs,
    list_skill_repository_summaries,
    list_skill_repository_tag_stats,
    lock_skill_repository_source,
    reset_skill_repository_status,
    retire_inactive_skill_listings,
    update_skill_repository_status_by_id,
)
from management.db.skill.repository import get_skill_by_name
from management.db.tag.repository import TagManagementDB
from management.services.notification.service import (
    create_repository_review_notification,
    deactivate_notifications,
)
from management.services.identity.display import (
    enrich_cas_usernames,
    enrich_repository_identities,
    repository_identity_fields,
)
from management.services.skill.naming import generate_available_copy_skill_name
from management.services.skill.service import SkillService

logger = logging.getLogger("skill_repository_service")
_REPOSITORY_LISTING_NOT_FOUND = "Repository listing not found"

_MY_SKILL_REPOSITORY_STATUSES = frozenset({
    STATUS_SHARED,
    STATUS_PENDING_REVIEW,
    STATUS_REJECTED,
})

_SU_STATUS_TRANSITIONS: FrozenSet[Tuple[str, str]] = frozenset({
    (STATUS_PENDING_REVIEW, STATUS_REJECTED),
    (STATUS_PENDING_REVIEW, STATUS_SHARED),
    (STATUS_SHARED, STATUS_NOT_SHARED),
})

_PUBLISHER_STATUS_TRANSITIONS: FrozenSet[Tuple[str, str]] = frozenset({
    (STATUS_NOT_SHARED, STATUS_PENDING_REVIEW),
    (STATUS_REJECTED, STATUS_PENDING_REVIEW),
    (STATUS_PENDING_REVIEW, STATUS_NOT_SHARED),
    (STATUS_REJECTED, STATUS_NOT_SHARED),
    (STATUS_SHARED, STATUS_NOT_SHARED),
})

_PUBLISHER_RESUBMIT_TRANSITIONS: FrozenSet[Tuple[str, str]] = frozenset({
    (STATUS_NOT_SHARED, STATUS_PENDING_REVIEW),
    (STATUS_REJECTED, STATUS_PENDING_REVIEW),
})

_ADMIN_REVIEW_STATUS_TRANSITIONS: FrozenSet[Tuple[str, str]] = frozenset({
    (STATUS_PENDING_REVIEW, STATUS_REJECTED),
    (STATUS_PENDING_REVIEW, STATUS_SHARED),
})

_MAX_LISTING_TAGS = 5
_MAX_LISTING_TAG_LENGTH = 20
_MAX_LISTING_ICON_LENGTH = 32
_MAX_COPY_NAME_LENGTH = 100


def _serialize_created_at(create_time: Any) -> Optional[str]:
    """Serialize DB create_time to an ISO string for API consumers."""
    if create_time is None:
        return None
    if hasattr(create_time, "isoformat"):
        return create_time.isoformat()
    return str(create_time)


def _to_summary_item(
    record: Dict[str, Any],
    *,
    can_take_down: Optional[bool] = None,
) -> Dict[str, Any]:
    """Map a DB record to a lightweight skill marketplace summary item."""
    item = {
        "id": record.get("skill_repository_id"),
        "skill_repository_id": record.get("skill_repository_id"),
        "skill_id": record.get("skill_id"),
        "submitted_by": record.get("submitted_by"),
        **repository_identity_fields(record),
        "name": record.get("name"),
        "description": record.get("description"),
        "source": record.get("source"),
        "status": record.get("status"),
        "category_id": record.get("category_id"),
        "tags": record.get("tags") or [],
        "icon": record.get("icon"),
        "downloads": record.get("downloads") or 0,
        "created_at": record.get("created_at") or _serialize_created_at(record.get("create_time")),
        "updated_at": record.get("updated_at") or _serialize_created_at(record.get("update_time")),
        "content": record.get("content"),
        "published_at": _serialize_created_at(record.get("published_at")),
    }
    if can_take_down is not None:
        item["can_take_down"] = can_take_down
    return item


def _to_detail_item(
    record: Dict[str, Any],
    *,
    is_updated: Optional[bool] = None,
) -> Dict[str, Any]:
    """Map a DB record to a skill marketplace detail payload."""
    snapshot = _as_dict(record.get("skill_info_json"))
    creator_id = str(snapshot.get("created_by") or "").strip()
    creator = get_user_tenant_by_user_id(creator_id) if creator_id else None
    author = str((creator or {}).get("user_email") or "").strip() or None
    record = {**record, "author": author}
    enrich_repository_identities([record], "skill")
    detail = {
        "skill_repository_id": record.get("skill_repository_id"),
        "skill_id": record.get("skill_id"),
        "name": record.get("name"),
        "description": record.get("description"),
        "source": record.get("source"),
        "author": author,
        "submitted_by": record.get("submitted_by"),
        **repository_identity_fields(record),
        "icon": record.get("icon"),
        "status": record.get("status"),
        "category_id": record.get("category_id"),
        "tags": record.get("tags") or _as_list(snapshot.get("tags")),
        "downloads": record.get("downloads") or 0,
        "created_at": _serialize_created_at(record.get("create_time")),
        "updated_at": _serialize_created_at(record.get("update_time")),
        "content": record.get("content"),
        "config_schemas": _as_dict(snapshot.get("config_schemas")),
        "config_values": _as_dict(snapshot.get("config_values")),
        "tool_ids": _as_list(snapshot.get("tool_ids")),
    }
    if is_updated is not None:
        detail["is_updated"] = is_updated
    return detail


def _as_list(value: Any) -> List[Any]:
    """Return list values safely for JSON snapshot fields."""
    return value if isinstance(value, list) else []


def _as_dict(value: Any) -> Dict[str, Any]:
    """Return dict values safely for JSON snapshot fields."""
    return value if isinstance(value, dict) else {}


def _normalize_mine_skill_tags(tags: Any) -> List[str]:
    """Return mine-tab skill tags as a validated string list."""
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except (json.JSONDecodeError, TypeError):
            return []

    if not isinstance(tags, list):
        return []

    return [
        tag.strip()
        for tag in tags
        if isinstance(tag, str) and tag.strip()
    ]


def _to_repository_info_item(record: Dict[str, Any]) -> Dict[str, Any]:
    """Map a repository DB row to a my-skills repository_info entry."""
    return {
        "skill_repository_id": record.get("skill_repository_id"),
        "status": record.get("status"),
        "content": record.get("content"),
        "create_time": _serialize_created_at(record.get("create_time")),
    }


def _matches_ownership(skill: Dict[str, Any], user_id: str, ownership_filter: str) -> bool:
    """Return whether a skill belongs to the requested ownership bucket."""
    if ownership_filter == OWNERSHIP_ALL:
        return True
    is_creator = str(skill.get("created_by")) == str(user_id)
    if ownership_filter == OWNERSHIP_CREATED:
        return is_creator
    if ownership_filter == OWNERSHIP_OTHERS:
        return not is_creator
    return True


def _matches_search(skill: Dict[str, Any], search: Optional[str]) -> bool:
    """Match mine-tab search against skill display fields and tags."""
    keyword = (search or "").strip().lower()
    if not keyword:
        return True

    haystack = [
        skill.get("name"),
        skill.get("description"),
        skill.get("source"),
        skill.get("created_by"),
    ]
    haystack.extend(_normalize_mine_skill_tags(skill.get("tags")))
    return any(keyword in str(value or "").lower() for value in haystack)


def _count_skills_by_ownership(skills: List[Dict[str, Any]], user_id: str) -> Dict[str, int]:
    """Count editable skills in each ownership bucket."""
    created = sum(
        1
        for skill in skills
        if str(skill.get("created_by")) == str(user_id)
    )
    others = len(skills) - created
    return {
        OWNERSHIP_ALL: len(skills),
        OWNERSHIP_CREATED: created,
        OWNERSHIP_OTHERS: others,
    }


def _paginate_mine_skills_with_optional_padding(
    filtered_skills: List[Dict[str, Any]],
    page: int,
    page_size: int,
    include_padding: bool,
) -> Tuple[List[Dict[str, Any]], int]:
    """Paginate mine skills with an optional create-skill placeholder at virtual index 0."""
    skill_count = len(filtered_skills)
    total = skill_count + 1 if include_padding else skill_count
    if total == 0:
        return [], 0

    offset = (page - 1) * page_size
    paged_entries: List[Dict[str, Any]] = []
    for slot in range(offset, min(offset + page_size, total)):
        if include_padding and slot == 0:
            paged_entries.append({"new_skill_padding": True})
        else:
            skill_index = slot - 1 if include_padding else slot
            paged_entries.append(filtered_skills[skill_index])
    return paged_entries, total


def _get_user_role(user_id: str) -> str:
    """Resolve user role from user_tenant_t; default to USER when unset."""
    user_tenant = get_user_tenant_by_user_id(user_id)
    if not user_tenant:
        return "USER"
    return roles_from_record(user_tenant)


def ensure_skill_repository_access(user_id: str) -> None:
    """Honor role-union access and explicit unified repository grants."""
    user_role = _get_user_role(user_id)
    if not has_permission(user_role, "skill_market:view"):
        raise ForbiddenError("User role USER is not authorized to access Skill Repository")


def _can_publish_skill(
    *,
    skill: Dict[str, Any],
    user_id: str,
    user_role: str,
) -> bool:
    """Return whether the user may submit the skill to the repository."""
    if has_permission(user_role, "skill_market:create"):
        return has_permission(user_role, "skill_market:full_scope") or str(skill.get("created_by")) == str(user_id)
    return False


def _resolve_submitter_email(user_id: str) -> Optional[str]:
    """Resolve submitter email from user_tenant_t for pending_review listings."""
    user_tenant = get_user_tenant_by_user_id(user_id) or {}
    email = str(user_tenant.get("user_email") or "").strip()
    return email or None


def _validate_create_listing_permission(
    *,
    user_id: str,
    skill_info: Dict[str, Any],
) -> None:
    """Only ADMIN, or DEV who created the skill, may share to marketplace."""
    user_role = _get_user_role(user_id)
    if _can_publish_skill(
        skill=skill_info,
        user_id=user_id,
        user_role=user_role,
    ):
        return
    raise ForbiddenError(
        f"User role {user_role} not authorized to create repository listing"
    )


def _normalize_listing_tags(tags: Any) -> List[str]:
    """Trim, deduplicate, and validate marketplace listing tags."""
    if tags is None:
        return []
    if not isinstance(tags, list):
        raise ValueError("tags must be a list of strings")

    normalized: List[str] = []
    seen: set[str] = set()
    for raw_tag in tags:
        if not isinstance(raw_tag, str):
            raise ValueError("tags must be a list of strings")
        tag = raw_tag.strip()
        if not tag:
            continue
        if len(tag) > _MAX_LISTING_TAG_LENGTH:
            raise ValueError(
                f"Each tag must be at most {_MAX_LISTING_TAG_LENGTH} characters"
            )
        if tag in seen:
            continue
        seen.add(tag)
        normalized.append(tag)

    if len(normalized) > _MAX_LISTING_TAGS:
        raise ValueError(f"tags must contain at most {_MAX_LISTING_TAGS} items")
    return normalized


def _validate_card_fields(repository_data: Dict[str, Any]) -> None:
    """Validate marketplace card fields required for listing submission."""
    icon = repository_data.get("icon") or "skill"
    if not icon or not isinstance(icon, str) or not icon.strip():
        raise ValueError("icon is required and must be a non-empty string")
    if len(icon.strip()) > _MAX_LISTING_ICON_LENGTH:
        raise ValueError(
            f"icon must be at most {_MAX_LISTING_ICON_LENGTH} characters"
        )
    repository_data["icon"] = icon.strip()

    category_id = repository_data.get("category_id")
    if category_id is not None and not isinstance(category_id, int):
        raise ValueError("category_id must be an integer")

    repository_data["tags"] = _normalize_listing_tags(repository_data.get("tags"))


def _build_skill_info_json(skill_info: Dict[str, Any]) -> Dict[str, Any]:
    """Build frozen metadata snapshot for a skill repository listing."""
    return {
        "skill_id": skill_info.get("skill_id"),
        "name": skill_info.get("name"),
        "description": skill_info.get("description"),
        "tags": skill_info.get("tags") or [],
        "content": skill_info.get("content") or "",
        "config_schemas": skill_info.get("config_schemas"),
        "config_values": skill_info.get("config_values"),
        "source": skill_info.get("source"),
        "group_ids": skill_info.get("group_ids") or [],
        "ingroup_permission": skill_info.get("ingroup_permission"),
        "tool_ids": skill_info.get("tool_ids") or [],
        "created_by": skill_info.get("created_by"),
    }


def _export_skill_zip_base64(
    *,
    skill_name: str,
    tenant_id: str,
) -> str:
    """Export a skill ZIP payload as base64 for frozen repository installation."""
    service = SkillService(tenant_id=tenant_id)
    exports = service.export_skills_by_names([skill_name], tenant_id=tenant_id)
    for item in exports:
        if item.get("skill_name") == skill_name and item.get("skill_zip_base64"):
            return item["skill_zip_base64"]
    raise ValueError(f"Failed to export skill ZIP for repository listing: {skill_name}")


def _build_repository_data_from_skill(
    skill_id: int,
    tenant_id: str,
    user_id: str,
    *,
    card_fields: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a repository upsert payload from the current skill snapshot."""
    service = SkillService(tenant_id=tenant_id)
    skill_info = service.get_skill_by_id(skill_id, tenant_id=tenant_id)
    if not skill_info:
        raise ValueError("Skill not found")

    _validate_create_listing_permission(user_id=user_id, skill_info=skill_info)

    skill_name = str(skill_info.get("name") or "").strip()
    if not skill_name:
        raise ValueError("Skill name is required")

    repository_data: Dict[str, Any] = {
        "skill_id": skill_id,
        "name": skill_name,
        "description": skill_info.get("description"),
        "source": skill_info.get("source"),
        "submitted_by": _resolve_submitter_email(user_id),
        "icon": "skill",
        "tags": skill_info.get("tags") or [],
        "skill_info_json": _build_skill_info_json(skill_info),
        "skill_zip_base64": _export_skill_zip_base64(
            skill_name=skill_name,
            tenant_id=tenant_id,
        ),
        "status": STATUS_PENDING_REVIEW,
    }

    if card_fields:
        for key in ("icon", "downloads", "category_id", "content"):
            if key in card_fields and card_fields[key] is not None:
                repository_data[key] = card_fields[key]
        if "tags" in card_fields and card_fields["tags"] is not None:
            repository_data["tags"] = card_fields["tags"]

    repository_data["content"] = (card_fields or {}).get("content") or ""
    return repository_data


def _reset_repository_peer_statuses(
    *,
    skill_repository_id: int,
    skill_id: int,
    status: str,
    publisher_tenant_id: str,
    db_session: Session,
) -> None:
    """Reset peer listings with the same status; also clear rejected when submitting."""
    reset_skill_repository_status(
        repository_id=skill_repository_id,
        skill_id=skill_id,
        status=status,
        publisher_tenant_id=publisher_tenant_id,
        db_session=db_session,
    )
    if status == STATUS_PENDING_REVIEW:
        reset_skill_repository_status(
            repository_id=skill_repository_id,
            skill_id=skill_id,
            status=STATUS_REJECTED,
            publisher_tenant_id=publisher_tenant_id,
            db_session=db_session,
        )


def _validate_create_payload(repository_data: Dict[str, Any]) -> None:
    """Validate required fields before inserting a repository listing."""
    required_fields = (
        "skill_id",
        "name",
        "skill_info_json",
        "skill_zip_base64",
    )
    missing = [
        field for field in required_fields
        if field not in repository_data or repository_data[field] is None
    ]
    if missing:
        raise ValueError(f"Missing required repository fields: {', '.join(missing)}")
    if not repository_data.get("name"):
        raise ValueError("name must be a non-empty string")
    if not isinstance(repository_data.get("skill_info_json"), dict):
        raise ValueError("skill_info_json must be a JSON object")
    if not isinstance(repository_data.get("skill_zip_base64"), str):
        raise ValueError("skill_zip_base64 must be a string")

    _validate_card_fields(repository_data)


@repository_transaction
def create_skill_repository_listing_impl(
    skill_id: int,
    tenant_id: str,
    user_id: str,
    *,
    card_fields: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Create or update a repository listing from the current skill snapshot."""
    from management.db.repository.transactions import current_repository_session, lock_repository_source
    session = current_repository_session()
    lock_repository_source(session, "skill", tenant_id, skill_id)
    if not lock_skill_repository_source(skill_id, db_session=session):
        raise ValueError("Skill not found")
    repository_data = _build_repository_data_from_skill(
        skill_id,
        tenant_id,
        user_id,
        card_fields=card_fields,
    )
    _validate_create_payload(repository_data)

    from management.services.repository.reviews import save_submission
    return save_submission("skill", skill_id, tenant_id, user_id, _get_user_role(user_id), repository_data)


def _validate_su_status_transition(
    transition: Tuple[str, str],
    current_status: str,
    new_status: str,
) -> None:
    if transition not in _SU_STATUS_TRANSITIONS:
        raise ValueError(
            f"Invalid status transition from '{current_status}' to '{new_status}'"
        )


def _can_manage_skill_listing(record: Dict[str, Any], user_role, user_id: str, tenant_id: str) -> bool:
    """Apply the same publisher scope to the action and the listing card."""
    if record.get("publisher_tenant_id") != tenant_id:
        return False
    if has_permission(user_role, "skill_market:full_scope"):
        return True
    snapshot = _as_dict(record.get("skill_info_json"))
    owner_user_id = snapshot.get("created_by") or record.get("publisher_user_id")
    return str(owner_user_id) == str(user_id)


def _validate_publisher_status_transition(
    *,
    user_role: str,
    transition: Tuple[str, str],
    current_status: str,
    new_status: str,
    record: Dict[str, Any],
    user_id: str,
    tenant_id: str,
) -> Optional[Dict[str, str]]:
    if not _can_manage_skill_listing(record, user_role, user_id, tenant_id):
        raise ForbiddenError("Not authorized to update this repository listing")
    if current_status == new_status:
        return None
    if has_permission(user_role, "skill_market:audit") and transition in _ADMIN_REVIEW_STATUS_TRANSITIONS:
        return None
    if transition not in _PUBLISHER_STATUS_TRANSITIONS:
        raise ValueError(
            f"Invalid status transition from '{current_status}' to '{new_status}'"
        )
    if transition in _PUBLISHER_RESUBMIT_TRANSITIONS:
        return {
            "publisher_tenant_id": tenant_id,
            "publisher_user_id": user_id,
        }
    return None


def _validate_repository_status_transition(
    *,
    user_role: str,
    current_status: str,
    new_status: str,
    record: Dict[str, Any],
    user_id: str,
    tenant_id: str,
) -> Optional[Dict[str, str]]:
    """Validate role, ownership, and allowed status transition."""
    transition = (current_status, new_status)

    if is_super_admin(user_role):
        if current_status == new_status:
            return None
        _validate_su_status_transition(transition, current_status, new_status)
        return None

    # Reviewers only need the audit point; they can approve or reject pending
    # submissions in their tenant but cannot take down other publishers' work.
    if has_permission(user_role, "skill_market:audit"):
        if record.get("publisher_tenant_id") != tenant_id:
            raise ForbiddenError("Not authorized to update this repository listing")
        if transition in _ADMIN_REVIEW_STATUS_TRANSITIONS:
            return None
        if not (
            has_permission(user_role, "skill_market:edit")
            or has_permission(user_role, "skill_market:create")
        ):
            raise ForbiddenError("Not authorized to update this repository status")

    if has_permission(user_role, "skill_market:edit") or has_permission(user_role, "skill_market:create"):
        return _validate_publisher_status_transition(
            user_role=user_role,
            transition=transition,
            current_status=current_status,
            new_status=new_status,
            record=record,
            user_id=user_id,
            tenant_id=tenant_id,
        )

    raise ForbiddenError(
        f"User role {user_role} not authorized to update repository status"
    )


@repository_transaction
def update_skill_repository_status_impl(
    *,
    skill_repository_id: int,
    status: str,
    user_id: str,
    tenant_id: str,
    content: Optional[str] = None,
) -> Dict[str, Any]:
    """Update a skill repository listing status by primary key."""
    if status not in VALID_REPOSITORY_STATUSES:
        raise ValueError(
            f"Invalid status '{status}'; must be one of: "
            f"{', '.join(sorted(VALID_REPOSITORY_STATUSES))}"
        )

    record = get_skill_repository_by_id_and_publisher(
        skill_repository_id,
        tenant_id,
    )
    if not record:
        raise ValueError(_REPOSITORY_LISTING_NOT_FOUND)

    current_status = record.get("status")
    publisher_updates: Optional[Dict[str, str]] = None
    user_role = _get_user_role(user_id)
    publisher_updates = _validate_repository_status_transition(
        user_role=user_role,
        current_status=current_status,
        new_status=status,
        record=record,
        user_id=user_id,
        tenant_id=tenant_id,
    )
    if status in (STATUS_SHARED, STATUS_REJECTED):
        with get_db_session() as session:
            if not lock_skill_repository_source(record["skill_id"], db_session=session):
                raise ValueError("Skill not found")
        from management.services.repository.reviews import decide_legacy_review
        return decide_legacy_review("skill", skill_repository_id, user_id, tenant_id, user_role, status, content)
    if status == STATUS_PENDING_REVIEW:
        return create_skill_repository_listing_impl(record["skill_id"], tenant_id, user_id, card_fields={"content": content})


    skill_id = record["skill_id"]
    with get_db_session() as session:
        source_active = lock_skill_repository_source(skill_id, db_session=session)

        rows_affected = update_skill_repository_status_by_id(
            repository_id=skill_repository_id,
            status=status,
            user_id=user_id,
            filter_publisher_tenant_id=tenant_id,
            publisher_tenant_id=publisher_updates["publisher_tenant_id"] if publisher_updates else None,
            publisher_user_id=publisher_updates["publisher_user_id"] if publisher_updates else None,
            content=content,
            expected_status=current_status,
            db_session=session,
        )
        if rows_affected == 0:
            raise ValueError(_REPOSITORY_LISTING_NOT_FOUND)

        _reset_repository_peer_statuses(
            skill_repository_id=skill_repository_id,
            skill_id=skill_id,
            status=status,
            publisher_tenant_id=tenant_id,
            db_session=session,
        )
        updated = get_skill_repository_by_id_and_publisher(skill_repository_id, tenant_id, db_session=session)
        if not updated:
            raise ValueError("Failed to load repository listing after update")
        retire_inactive_skill_listings(
            skill_id,
            tenant_id,
            user_id=user_id,
            db_session=session,
            keep_repository_id=skill_repository_id if source_active and status == STATUS_NOT_SHARED else None,
        )

    _handle_review_status_notifications(
        current_status=current_status,
        new_status=status,
        updated=updated,
        skill_repository_id=skill_repository_id,
        user_id=user_id,
        content=content,
    )

    enrich_repository_identities([updated], "skill")
    return _to_summary_item(updated)


def _handle_review_status_notifications(
    *,
    current_status: str,
    new_status: str,
    updated: Dict[str, Any],
    skill_repository_id: int,
    user_id: str,
    content: Optional[str] = None,
) -> None:
    """Send review-result notification and deactivate pending-review notification."""
    if current_status != new_status and new_status in (STATUS_SHARED, STATUS_REJECTED):
        details: Dict[str, Any] = {
            "name": updated.get("name"),
            "skill_repository_id": skill_repository_id,
            "skill_id": updated.get("skill_id"),
        }
        if content:
            details["content"] = content
        create_repository_review_notification(
            resource_type=RESOURCE_TYPE_SKILL_REPOSITORY,
            review_status=new_status,
            receiver_user_id=updated.get("submitted_user_id") or updated["publisher_user_id"],
            details=details,
            tenant_id=updated.get("publisher_tenant_id"),
            unique_id=skill_repository_id,
            created_by=user_id,
        )

    if current_status == STATUS_PENDING_REVIEW and new_status != STATUS_PENDING_REVIEW:
        deactivate_notifications(
            event_type=EVENT_TYPE_REPOSITORY_REVIEW_PENDING,
            resource_type=RESOURCE_TYPE_SKILL_REPOSITORY,
            unique_id=skill_repository_id,
            updated_by=user_id,
        )


def _extract_duplicate_skill_name(error_message: str) -> Optional[str]:
    """Extract duplicate skill name from existing SkillException messages."""
    match = re.search(r"Skill '([^']+)' already exists", error_message)
    if match:
        return match.group(1)
    return None


def _generate_available_copy_skill_name(
    *,
    base_name: str,
    tenant_id: str,
    language: str = LANGUAGE["ZH"],
) -> str:
    """Generate an available skill name for repository copy within the tenant."""
    unavailable_names: set[str] = set()
    while True:
        candidate = generate_available_copy_skill_name(
            base_name,
            unavailable_names,
            language=language,
        )
        if not get_skill_by_name(candidate, tenant_id):
            return candidate
        unavailable_names.add(candidate)


def install_skill_from_repository_impl(
    *,
    skill_repository_id: int,
    tenant_id: str,
    user_id: str,
    target_name: Optional[str] = None,
    language: str = LANGUAGE["ZH"],
) -> Dict[str, Any]:
    """Install a shared skill repository listing into the current tenant."""
    record = get_skill_repository_by_id_and_publisher(
        skill_repository_id,
        None if ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY else tenant_id,
    )
    if not record:
        raise ValueError(_REPOSITORY_LISTING_NOT_FOUND)
    if record.get("status") != STATUS_SHARED:
        raise ValueError("Repository listing is not available for install")

    skill_zip_base64 = record.get("skill_zip_base64")
    if not isinstance(skill_zip_base64, str) or not skill_zip_base64.strip():
        raise ValueError("Repository listing has no skill ZIP payload")

    try:
        zip_bytes = base64.b64decode(skill_zip_base64, validate=True)
    except Exception as exc:
        raise ValueError("Repository listing has invalid skill ZIP payload") from exc

    copy_skill_name = str(target_name or "").strip()
    if not copy_skill_name:
        copy_skill_name = _generate_available_copy_skill_name(
            base_name=str(record.get("name") or "").strip(),
            tenant_id=tenant_id,
            language=language,
        )
    if not copy_skill_name:
        raise ValueError("Skill name is required")
    if len(copy_skill_name) > _MAX_COPY_NAME_LENGTH:
        raise ValueError(
            f"Skill name must be at most {_MAX_COPY_NAME_LENGTH} characters"
        )

    try:
        # The installed skill is a new skill of the caller and starts without a
        # grant, like every other new skill; the caller decides who else may use it.
        created_skill = SkillService(tenant_id=tenant_id).create_skill_from_zip_bytes(
            zip_bytes=zip_bytes,
            skill_name=copy_skill_name,
            source="repository",
            source_repository_id=skill_repository_id,
            user_id=user_id,
            tenant_id=tenant_id,
        )
    except SkillException as exc:
        message = str(exc)
        if "already exists" in message.lower():
            duplicate_name = _extract_duplicate_skill_name(message) or copy_skill_name
            raise SkillDuplicateError([duplicate_name]) from exc
        raise

    return {
        "skill_id": created_skill.get("skill_id"),
        "name": created_skill.get("name"),
        "description": created_skill.get("description"),
        "source": created_skill.get("source"),
        "tags": created_skill.get("tags") or [],
    }


def _list_repository_info_by_skill_id(
    paged_skills: List[Dict[str, Any]],
    tenant_id: str,
) -> Dict[int, List[Dict[str, Any]]]:
    skill_ids = [
        int(skill["skill_id"])
        for skill in paged_skills
        if skill.get("skill_id") is not None
    ]
    if not skill_ids:
        return {}

    repository_by_skill_id: Dict[int, List[Dict[str, Any]]] = {}
    repository_records = list_skill_repository_by_skill_ids(
        skill_ids,
        statuses=_MY_SKILL_REPOSITORY_STATUSES,
        publisher_tenant_id=tenant_id,
    )
    for record in repository_records:
        skill_id = record.get("skill_id")
        if skill_id is None:
            continue
        repository_by_skill_id.setdefault(int(skill_id), []).append(record)
    return repository_by_skill_id


def _to_mine_skill_item(
    skill: Dict[str, Any],
    *,
    user_id: str,
    user_role: str,
    repository_by_skill_id: Dict[int, List[Dict[str, Any]]],
    managed_tags_by_skill_id: Dict[str, List[str]],
) -> Dict[str, Any]:
    if skill.get("new_skill_padding"):
        return {"new_skill_padding": True}

    skill_id = skill.get("skill_id")
    managed_tags = (
        managed_tags_by_skill_id.get(str(skill_id), [])
        if skill_id is not None
        else []
    )
    repository_records = (
        repository_by_skill_id.get(int(skill_id), [])
        if skill_id is not None
        else []
    )
    # Repository rows are ordered newest first, matching the card's shared listing.
    shared_listing = next(
        (record for record in repository_records if record.get("status") == STATUS_SHARED),
        {},
    )
    return {
        "skill_id": skill_id,
        "name": skill.get("name"),
        "description": skill.get("description"),
        "source": skill.get("source"),
        "tags": managed_tags or _normalize_mine_skill_tags(skill.get("tags")),
        "group_ids": skill.get("group_ids") or [],
        "ingroup_permission": skill.get("ingroup_permission"),
        "created_by": skill.get("created_by"),
        "created_at": skill.get("create_time"),
        "updated_at": skill.get("update_time"),
        "permission": skill.get("permission"),
        "can_publish": _can_publish_skill(
            skill=skill,
            user_id=user_id,
            user_role=user_role,
        ),
        "downloads": shared_listing.get("downloads") or 0,
        "repository_info": [_to_repository_info_item(record) for record in repository_records],
    }


def _enrich_mine_skill_authors(items: List[Dict[str, Any]]) -> None:
    """Resolve display-only creators for the current page without changing IDs."""
    creator_ids = sorted({str(item["created_by"]) for item in items if item.get("created_by")})
    if not creator_ids:
        return
    try:
        emails = get_user_email_map(creator_ids)
    except Exception:
        logger.warning("Skill author display lookup failed", exc_info=True)
        emails = {}
    for item in items:
        if item.get("new_skill_padding"):
            continue
        email = emails.get(str(item.get("created_by") or ""))
        item["author"] = email.strip() if isinstance(email, str) and email.strip() else None
    enrich_cas_usernames(
        items,
        {"author_cas_username": "created_by"},
        email_fields={"author_cas_username": "author"},
    )


def list_my_editable_skills_impl(
    tenant_id: str,
    user_id: str,
    ownership: str = OWNERSHIP_ALL,
    *,
    page: int = 1,
    page_size: int = 10,
    search: Optional[str] = None,
    new_skill_padding: bool = False,
    tag_predicates: Optional[list] = None,
) -> Dict[str, Any]:
    """List editable skills for the current user with repository listing info."""
    normalized_ownership = (ownership or OWNERSHIP_ALL).strip().lower()
    if normalized_ownership not in VALID_OWNERSHIP_FILTERS:
        raise ValueError(
            f"Invalid ownership filter: {ownership}. "
            f"Allowed values: {', '.join(sorted(VALID_OWNERSHIP_FILTERS))}."
        )

    safe_page = max(int(page or 1), 1)
    safe_page_size = max(int(page_size or 10), 1)

    user_role = _get_user_role(user_id)
    skills = SkillService(tenant_id=tenant_id).list_visible_skills(
        tenant_id=tenant_id,
        user_id=user_id,
    )
    if tag_predicates:

        skill_ids = [
            str(skill["skill_id"])
            for skill in skills
            if skill.get("skill_id") is not None
        ]
        matched_ids = set(
            TagManagementDB.filter_authorized_resource_ids(
                tenant_id,
                "skill",
                skill_ids,
                tag_predicates,
            )
        )
        skills = [
            skill
            for skill in skills
            if str(skill.get("skill_id")) in matched_ids
        ]
    counts = _count_skills_by_ownership(skills, user_id)

    filtered_skills = [
        skill for skill in skills
        if _matches_ownership(skill, user_id, normalized_ownership)
        and _matches_search(skill, search)
    ]
    include_padding = (
        new_skill_padding
        and normalized_ownership == OWNERSHIP_ALL
        and not (search and search.strip())
        and not tag_predicates
    )
    paged_skills, total = _paginate_mine_skills_with_optional_padding(
        filtered_skills,
        page=safe_page,
        page_size=safe_page_size,
        include_padding=include_padding,
    )

    repository_by_skill_id = _list_repository_info_by_skill_id(
        paged_skills,
        tenant_id,
    )

    managed_tags_by_skill_id = TagManagementDB.list_resource_assignment_display_values_by_ids(
        tenant_id=tenant_id,
        resource_type="skill",
        resource_ids=[
            str(skill["skill_id"])
            for skill in paged_skills
            if skill.get("skill_id") is not None
        ],
    )
    items = [
        _to_mine_skill_item(
            skill,
            user_id=user_id,
            user_role=user_role,
            repository_by_skill_id=repository_by_skill_id,
            managed_tags_by_skill_id=managed_tags_by_skill_id,
        )
        for skill in paged_skills
    ]
    _enrich_mine_skill_authors(items)

    return {
        "items": items,
        "counts": counts,
        "pagination": {
            "page": safe_page,
            "page_size": safe_page_size,
            "total": total,
            "total_pages": math.ceil(total / safe_page_size) if total else 0,
        },
    }


def count_my_editable_skills_impl(
    *,
    tenant_id: str,
    user_id: str,
) -> Dict[str, Any]:
    """Count visible skills without loading content, tool relations, or YAML files."""
    skills = SkillService(
        tenant_id=tenant_id
    ).list_visible_skill_permission_summaries(
        tenant_id=tenant_id,
        user_id=user_id,
    )
    return {"counts": _count_skills_by_ownership(skills, user_id)}


_TENANT_SCOPED_REPOSITORY_STATUSES = frozenset(
    {STATUS_NOT_SHARED, STATUS_PENDING_REVIEW, STATUS_REJECTED}
)


def _repository_publisher_scope(tenant_id: str, status: Optional[str]) -> str | None:
    """Return the tenant scope for a repository query.

    Cross-tenant repository mode only broadens visibility for approved
    listings. Draft and review records remain private to their publisher
    tenant, including when the caller omits a status filter.
    """
    if ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY and status == STATUS_SHARED:
        return None
    return tenant_id


def list_skill_repository_listings_impl(
    tenant_id: str,
    *,
    user_id: str,
    status: Optional[str] = None,
    skill_id: Optional[int] = None,
    category_id: Optional[int] = None,
    page: int = 1,
    page_size: int = 10,
    search: Optional[str] = None,
    tag_predicates: Optional[list] = None,
    tag: Optional[str] = None,
    sort_by_update_time: bool = False,
    include_installations: bool = False,
    sort_by_published_time: bool = False,
    ownership: Optional[str] = None,
) -> Dict[str, Any]:
    """List skill repository listings for the caller tenant with optional filters."""
    if status is not None and status not in VALID_REPOSITORY_STATUSES:
        raise ValueError(
            f"Invalid status '{status}'; must be one of: "
            f"{', '.join(sorted(VALID_REPOSITORY_STATUSES))}"
        )

    skill_ids = None
    publisher_skill_ids = None
    if tag_predicates and ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY:
        repository_refs = list_skill_repository_skill_refs(
            publisher_tenant_id=_repository_publisher_scope(tenant_id, status),
            status=status,
        )
        refs_by_publisher: Dict[str, List[int]] = {}
        for ref in repository_refs:
            publisher_tenant_id = str(ref.get("publisher_tenant_id") or "")
            skill_id = ref.get("skill_id")
            if publisher_tenant_id and skill_id is not None:
                refs_by_publisher.setdefault(publisher_tenant_id, []).append(
                    int(skill_id)
                )

        publisher_skill_ids = {}
        for publisher_tenant_id, publisher_ids in refs_by_publisher.items():
            matched_ids = TagManagementDB.filter_authorized_resource_ids(
                publisher_tenant_id,
                "skill",
                [str(skill_id) for skill_id in dict.fromkeys(publisher_ids)],
                tag_predicates,
            )
            publisher_skill_ids[publisher_tenant_id] = [
                int(skill_id) for skill_id in matched_ids
            ]
    elif tag_predicates:
        visible_skill_ids = [
            str(skill["skill_id"])
            for skill in SkillService(tenant_id=tenant_id).list_visible_skills(
                tenant_id=tenant_id,
                user_id=user_id,
            )
            if skill.get("skill_id") is not None
        ]
        matched_ids = TagManagementDB.filter_authorized_resource_ids(
            tenant_id,
            "skill",
            visible_skill_ids,
            tag_predicates,
        )
        skill_ids = [int(skill_id) for skill_id in matched_ids]

    user_role = _get_user_role(user_id)
    repository_list_kwargs = {
        "publisher_tenant_id": _repository_publisher_scope(tenant_id, status),
        "status": status,
        "skill_id": skill_id,
        "skill_ids": skill_ids,
        "category_id": category_id,
        "page": page,
        "page_size": page_size,
        "search": search,
        "tag": tag,
        "sort_by_update_time": sort_by_update_time,
    }
    if publisher_skill_ids is not None:
        repository_list_kwargs["publisher_skill_ids"] = publisher_skill_ids
    if not has_permission(user_role, "skill_market:audit") and status != STATUS_SHARED:
        repository_list_kwargs["review_user_id"] = user_id
    if sort_by_published_time:
        repository_list_kwargs["sort_by_published_time"] = True
    if ownership:
        repository_list_kwargs["creator_filter"] = (user_id, ownership == "created")

    result = list_skill_repository_summaries(
        **repository_list_kwargs,
    )
    enrich_repository_identities(result.get("items", []), "skill")
    installation_info = {}
    if include_installations:
        from management.services.repository.skill_installations import get_installation_states
        installation_info = get_installation_states(
            [record["skill_repository_id"] for record in result.get("items", [])], tenant_id, user_id, user_role,
            source_skill_ids={record["skill_repository_id"]: record["skill_id"]
                              for record in result.get("items", []) if record.get("skill_id") is not None})

    return {
        "items": [
            {**installation_info.get(str(record["skill_repository_id"]), {}), **_to_summary_item(
                record,
                can_take_down=(
                    record.get("status") == STATUS_SHARED
                    and (
                        is_super_admin(user_role)
                        or (
                            (
                                has_permission(user_role, "skill_market:create")
                                or has_permission(user_role, "skill_market:edit")
                            )
                            and _can_manage_skill_listing(record, user_role, user_id, tenant_id)
                        )
                    )
                ),
            )}
            for record in result.get("items", [])
        ],
        "pagination": result.get("pagination"),
    }


def list_skill_repository_tag_stats_impl(tenant_id: str) -> List[Dict[str, Any]]:
    """Return shared repository tag values with counts for one tenant."""
    return list_skill_repository_tag_stats(
        None if ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY else tenant_id
    )


def get_skill_repository_listing_detail_impl(
    skill_repository_id: int,
    tenant_id: str,
) -> Dict[str, Any]:
    """Load a skill repository listing and return a frozen detail payload for the UI."""
    record = get_skill_repository_by_id_and_publisher(
        skill_repository_id,
        None if ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY else tenant_id,
    )
    if not record:
        raise ValueError(_REPOSITORY_LISTING_NOT_FOUND)
    if (
        ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY
        and record.get("status") in _TENANT_SCOPED_REPOSITORY_STATUSES
        and str(record.get("publisher_tenant_id")) != str(tenant_id)
    ):
        raise ValueError(_REPOSITORY_LISTING_NOT_FOUND)

    detail = _to_detail_item(record)
    if record.get("status") == STATUS_SHARED:
        detail["published_at"] = _serialize_created_at(record.get("published_at"))
        detail["agent_reference_count"] = count_skill_repository_agent_references(
            skill_repository_id, record["skill_id"], tenant_id
        )
        archive = record.get("skill_zip_base64")
        if isinstance(archive, str) and archive.strip():
            detail["skill_zip_base64"] = archive
        else:
            content = _as_dict(record.get("skill_info_json")).get("content")
            if isinstance(content, str):
                detail["skill_info_json"] = {"content": content}
    return detail
