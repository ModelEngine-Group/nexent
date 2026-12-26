# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Record-level entry checks for skill management, kept apart from the service module so routes can stub them."""

from contracts.errors.exceptions import ResourceBindingError
from infrastructure.rdb.account_access import get_user_role_by_tenant
from infrastructure.skill_access import resolve_skill_grants
from management.db.skill import repository as skill_db


def require_visible_skills(tenant_id: str, user_id: str | None, skill_ids) -> None:
    """Refuse to bind skills the caller holds no grant for.

    Any grant, ``view`` or ``edit``, is enough to bind a skill to an Agent the
    caller may edit, the same rule MCP tools follow. Access comes from the
    unified grant table. A skill of another tenant, a deleted skill and a
    skill without a grant for the caller are all answered as not visible.
    Only the skills in ``skill_ids`` are checked, so a caller passes the ids
    of the new bindings and an instance that is already bound stays.

    Raises:
        ResourceBindingError: ``resource_not_visible`` when the caller cannot
            see one of the skills.
    """
    wanted = set(skill_ids)
    if not wanted:
        return
    if not user_id:
        raise ResourceBindingError("resource_not_visible")
    skills = skill_db.list_skill_access_summaries(tenant_id, sorted(wanted))
    user_role = get_user_role_by_tenant(user_id=user_id, tenant_id=tenant_id)
    grants = resolve_skill_grants(skills, user_id=user_id, user_role=user_role)
    if wanted - set(grants):
        raise ResourceBindingError("resource_not_visible")
