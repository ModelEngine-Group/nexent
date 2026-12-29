# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Skill visibility, editing and access-change policy.

Access comes from the unified grant table only. The two group columns on the
skill row hold a summary of the grants for older clients and grant nothing.
"""

from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from contracts.constants.constants import STATUS_SHARED
from contracts.errors.exceptions import ForbiddenError, SkillException
from infrastructure.rdb.account_access import get_user_role_by_tenant
from infrastructure.skill_access import (
    is_skill_creator,
    legacy_skill_grant_summary,
    load_skill_grant_items,
    resolve_skill_grant,
    resolve_skill_grants,
    same_skill_grant_items,
    skill_grant_items,
    skill_request_carries_grant,
)
from permission.authorization.full_scope import has_full_scope
from permission.authorization.grants import GrantAction, GrantScope, ResourceType

SKILL_UPDATE_FORBIDDEN_MESSAGE = "Not authorized to update this skill"
_SKILL_ACCESS_UPDATE_FORBIDDEN_MESSAGE = "Not authorized to update skill access"


def require_installable_skill_listing(
    repository_id: int,
    tenant_id: str,
    *,
    lock_session: Session | None = None,
) -> dict:
    """Resolve a visible shared Skill listing and lock it when saving a copy."""
    from contracts.constants.environment import ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY
    from management.db.skill.catalog import get_skill_repository_by_id_and_publisher

    publisher_tenant_id = None if ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY else tenant_id
    if lock_session is None:
        listing = get_skill_repository_by_id_and_publisher(repository_id, publisher_tenant_id)
    else:
        listing = get_skill_repository_by_id_and_publisher(
            repository_id, publisher_tenant_id, db_session=lock_session, for_update=True
        )
    if not listing:
        raise ValueError("Repository listing not found")
    if listing.get("status") != STATUS_SHARED:
        raise ValueError("Repository listing is not available for install")
    return listing


def _skill_tenant_id(skill: Dict[str, Any], tenant_id: Optional[str] = None) -> str:
    """Return the tenant that owns the skill; a caller may supply it for a partial record."""
    return tenant_id or skill.get("tenant_id") or ""


def _skill_role(skill: Dict[str, Any], user_id: str, tenant_id: Optional[str] = None):
    """Return the caller's roles within the tenant that owns the skill.

    The lookup is tenant-scoped, so a role held in another tenant grants
    nothing here.
    """
    return get_user_role_by_tenant(user_id=user_id, tenant_id=_skill_tenant_id(skill, tenant_id))


def skill_access(skill: Dict[str, Any], user_id: Optional[str], tenant_id: Optional[str] = None):
    """Return the caller's access to a skill: ``EDIT``, ``VIEW`` or ``None`` when it may not see it."""
    if not user_id:
        return None
    return resolve_skill_grant(skill, user_id=user_id, user_role=_skill_role(skill, user_id, tenant_id))


def skill_access_map(skills, *, user_id: Optional[str], tenant_id: str) -> dict:
    """Resolve many skills of one tenant with one grant query.

    Returns a map of ``skill_id`` to the caller's access. A skill the caller
    may not see is left out of the map. The caller's roles are read within
    ``tenant_id``, so a role held in another tenant grants nothing here.
    """
    if not user_id:
        return {}
    user_role = get_user_role_by_tenant(user_id=user_id, tenant_id=tenant_id)
    return resolve_skill_grants(skills, user_id=user_id, user_role=user_role)


def _can_edit_skill(skill: Dict[str, Any], user_id: Optional[str], tenant_id: Optional[str] = None) -> bool:
    """Return whether the caller may change the content of a skill."""
    return skill_access(skill, user_id, tenant_id) == GrantAction.EDIT


def _require_editable_skill(
    skill: Dict[str, Any], identifier, user_id: Optional[str], tenant_id: Optional[str] = None
) -> None:
    """Refuse an update of a skill the caller may not edit.

    Raises:
        SkillException: The caller may not see the skill, answered as not found
            the same way the list leaves it out.
        ForbiddenError: The caller may only view the skill.
    """
    access = skill_access(skill, user_id, tenant_id)
    if access is None:
        raise SkillException(f"Skill not found: {identifier}")
    if access != GrantAction.EDIT:
        raise ForbiddenError(SKILL_UPDATE_FORBIDDEN_MESSAGE)


def _can_manage_skill_access(skill: Dict[str, Any], user_id: Optional[str], tenant_id: Optional[str] = None) -> bool:
    """Return whether the caller may change who may use a skill.

    Only the creator and a full-scope role may. A user who holds an ``edit``
    grant may change the content but not the grants.
    """
    if not user_id:
        return False
    return is_skill_creator(user_id, skill) or has_full_scope(
        _skill_role(skill, user_id, tenant_id), ResourceType.SKILL, tenant_id=_skill_tenant_id(skill, tenant_id)
    )


def _has_skill_access_changes(
    existing: Dict[str, Any], skill_data, tenant_id: Optional[str] = None
) -> bool:
    """Return whether an update would change the grants of a skill.

    A request that repeats the stored grants is not an access change: the
    caller is not refused and the grant table is left untouched, so an older
    form that echoes the two summary columns cannot downgrade a grant.
    """
    requested = skill_grant_items(skill_data, existing)
    if requested is None:
        return False
    if skill_request_carries_grant(skill_data):
        stored = load_skill_grant_items(
            tenant_id=_skill_tenant_id(existing, tenant_id), skill_id=existing["skill_id"]
        )
    else:
        summary_group_ids, summary_permission = legacy_skill_grant_summary(existing)
        stored = skill_grant_items({"group_ids": summary_group_ids, "ingroup_permission": summary_permission})
    return not same_skill_grant_items(requested, stored)


def _resolve_skill_access_update(
    existing: Dict[str, Any], skill_data, user_id: Optional[str] = None, tenant_id: Optional[str] = None
) -> list | GrantScope | None:
    """Check the grant part of an update and return the grants it writes.

    ``None`` means the grant table is left untouched: the request carries no
    grant information, or it repeats the stored grants.

    Raises:
        ForbiddenError: The update changes the grants and the caller may only
            edit the skill.
    """
    if not _has_skill_access_changes(existing, skill_data, tenant_id):
        return None
    if user_id and not _can_manage_skill_access(existing, user_id, tenant_id):
        raise ForbiddenError(_SKILL_ACCESS_UPDATE_FORBIDDEN_MESSAGE)
    return skill_grant_items(skill_data, existing)
