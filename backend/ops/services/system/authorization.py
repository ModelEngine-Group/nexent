# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorize system configuration through the shared operations permission model."""

from permission.authorization.roles import is_super_admin
from fastapi import HTTPException

from permission.operations.scope import operations_scope


def authorize_operations(user, permission="ops.configuration:read"):
    """Return the actor ID after enforcing SU and the requested operations permission."""
    if not is_super_admin(user.effective_roles):
        raise HTTPException(status_code=403, detail="Super administrator role required")
    operations_scope(user, None, permission)
    return user.user_id


def authorize_configuration_write(user):
    """Require the explicit platform write grant for operations actors."""
    return authorize_operations(user, "ops.configuration:update")
