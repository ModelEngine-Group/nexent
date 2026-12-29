# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from sqlalchemy.orm import Session

from contracts.constants.constants import STATUS_SHARED
from contracts.constants.environment import ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY


def require_installable_skill_listing(
    repository_id: int,
    tenant_id: str,
    *,
    lock_session: Session | None = None,
) -> dict:
    """Resolve a visible shared Skill listing and lock it when saving a copy."""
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
