# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""FastAPI permission dependencies."""

from typing import Callable

from fastapi import Depends, HTTPException

from permission.authentication.session import authenticate
from nexent.authz import Access, PermissionResult, resolve
from nexent.authz.access import permission_code
from permission.authorization.models import CurrentUser
from permission.authorization.rbac import has_permission


def _operator_groups(current_user: CurrentUser) -> tuple[int, ...]:
    """Read the operator's groups; only scoped results need this query."""
    from infrastructure.rdb.account_access import query_group_ids_by_user

    return tuple(int(group) for group in query_group_ids_by_user(current_user.user_id) or ())


def _deny(permission: str) -> HTTPException:
    return HTTPException(
        status_code=403,
        detail=f"Missing required permission: {permission_code(permission)}",
    )


def require(permission: str, *, alternative: str | None = None) -> Callable[[CurrentUser], CurrentUser]:
    """Return a dependency that requires the given permission string."""

    def dependency(current_user: CurrentUser = Depends(authenticate)) -> CurrentUser:
        roles = current_user.effective_roles
        if not has_permission(roles, permission, tenant_id=current_user.tenant_id) and not (
            alternative and has_permission(roles, alternative, tenant_id=current_user.tenant_id)
        ):
            raise _deny(permission)
        return current_user

    return dependency


def require_permission(
    permission: str, *, alternative: str | None = None
) -> Callable[[CurrentUser], CurrentUser]:
    """Annotation-style permission dependency: denied requests never run the handler."""
    return require(permission, alternative=alternative)


def require_access(permission: str) -> Callable[[CurrentUser], PermissionResult]:
    """Dependency returning the three-state outcome plus the operator groups.

    ``groups`` is filled only for the scoped outcome, so business modules can
    join the grant table without asking for groups when the caller has full
    scope or no permission at all.
    """

    def dependency(current_user: CurrentUser = Depends(authenticate)) -> PermissionResult:
        result = resolve(
            current_user.effective_roles,
            permission,
            groups=current_user.groups,
            tenant_id=current_user.tenant_id,
        )
        if result.access is Access.NONE:
            raise _deny(permission)
        if result.access is Access.SCOPED and not result.groups:
            result = PermissionResult(access=Access.SCOPED, groups=_operator_groups(current_user))
        return result

    return dependency
