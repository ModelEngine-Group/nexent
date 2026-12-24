# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant-scope authorization helpers."""

from http import HTTPStatus

from fastapi import HTTPException

from contracts.access.roles import has_any_role
from permission.authorization.models import CurrentUser
from permission.authorization.roles import is_super_admin


def resolve_tenant_scope(
    current_user: CurrentUser,
    tenant_id: str | None = None,
    *,
    allow_all_tenants: bool = False,
    denied_detail: str = "Resource reads are limited to your tenant",
) -> str | None:
    """Limit tenant selection to the authenticated tenant unless the caller is SU."""
    if is_super_admin(current_user.effective_roles):
        return tenant_id if tenant_id is not None or allow_all_tenants else current_user.tenant_id
    if not current_user.tenant_id or (tenant_id is not None and tenant_id != current_user.tenant_id):
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=denied_detail)
    return current_user.tenant_id
