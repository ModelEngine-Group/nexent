# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Full-scope lookup shared by every resource type that uses resource grants."""

from contracts.constants.constants import CAN_EDIT_ALL_USER_ROLES
from contracts.access.roles import has_any_role
from permission.authorization.grants import ResourceType
from permission.authorization.rbac import has_permission


def has_full_scope(role, resource_type: ResourceType, *, tenant_id: str | None = None) -> bool:
    """Return whether ``role`` may act on every ``resource_type`` resource of its tenant.

    A ``<resource_type>:full_scope`` permission point decides when the permission
    catalog declares one. Until then the roles that edit all resources of a
    tenant have full scope.
    """
    if has_permission(role, f"{resource_type}:full_scope", tenant_id=tenant_id):
        return True
    return has_any_role(role, CAN_EDIT_ALL_USER_ROLES)
