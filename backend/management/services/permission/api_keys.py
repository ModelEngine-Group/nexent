# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Shared business logic for tenant API user and API key management."""

from management.db.identity.user_tenant import get_user_role_by_tenant
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from contracts.errors.exceptions import (
    ForbiddenError,
    NotFoundException,
    ValidationError,
)
from contracts.access.roles import has_any_role
from infrastructure.rdb.client import get_db_session
from management.db.identity.account import create_account
from management.db.identity.group import add_user_to_group, query_groups
from permission.authorization.rbac import has_permission
from permission.authorization.roles import is_super_admin, is_tenant_admin
from contracts.access.roles import CUSTOM_ROLE_PATTERN
from management.db.identity.custom_role import custom_roles_available, role_names_for
from management.db.identity.token import (
    create_token,
    generate_access_key,
    list_active_tokens_by_tenant,
    soft_delete_tokens_by_user,
)
from management.db.identity.user_tenant import (
    get_user_tenant_by_email,
    get_user_tenant_in_tenant,
    insert_user_tenant,
)
from management.services.identity.display import enrich_cas_usernames
from management.services.identity.groups import get_tenant_default_group_id


def _require_tenant_admin(actor_tenant_id: str, actor_role: str | tuple[str, ...],
                          permission: str = "api_key:edit") -> None:
    if not has_permission(actor_role, permission):
        raise ForbiddenError("Only administrators can manage API keys")
    if not actor_tenant_id:
        raise ForbiddenError("Tenant context is required")


def _resolve_group(tenant_id: str, group_id: Optional[int]) -> Dict[str, Any]:
    resolved_group_id = group_id or get_tenant_default_group_id(tenant_id)
    if not resolved_group_id:
        raise ValidationError("The tenant does not have a default user group")

    group = query_groups(resolved_group_id)
    if not group or group.get("tenant_id") != tenant_id:
        raise NotFoundException("User group not found in the caller tenant")
    return group


def _resolve_target(
    tenant_id: str, user_id: Optional[str], email: Optional[str]
) -> Dict[str, Any]:
    target = None
    if user_id:
        target = get_user_tenant_in_tenant(user_id.strip(), tenant_id)
        if not target or target.get("tenant_id") != tenant_id:
            raise ForbiddenError(
                "Cannot manage API keys for a user outside the caller tenant"
            )
    elif email:
        target = get_user_tenant_by_email(email, tenant_id)
    else:
        raise ValidationError("Exactly one of user_id or email must be provided")

    if not target:
        raise NotFoundException("Target user not found in the caller tenant")
    return target


def create_api_users_batch(
    *,
    actor_user_id: str,
    actor_tenant_id: str,
    actor_role: str | tuple[str, ...],
    role: str = "USER",
    group_id: Optional[int] = None,
    count: int = 1,
) -> List[Dict[str, Any]]:
    """Create API-only users, group memberships, and keys."""
    _require_tenant_admin(actor_tenant_id, actor_role, "api_key:create")
    normalized_role = role.strip().upper() if isinstance(role, str) else ""
    if normalized_role not in {"DEV", "USER"} and not CUSTOM_ROLE_PATTERN.fullmatch(normalized_role):
        raise ValidationError("API user role must be DEV, USER or a custom role of the tenant")
    if count < 1 or count > 100:
        raise ValidationError("API user count must be between 1 and 100")

    group = _resolve_group(actor_tenant_id, group_id)
    created: List[Dict[str, Any]] = []
    with get_db_session() as session:
        if not custom_roles_available(session, actor_tenant_id, [normalized_role]):
            raise ValidationError("Role does not exist in the tenant")
        for _ in range(count):
            user_id = str(uuid.uuid4())
            create_account(None, user_id=user_id, api_only=True,
                           created_by=actor_user_id, db_session=session)
            insert_user_tenant(
                user_id=user_id,
                tenant_id=actor_tenant_id,
                user_role=normalized_role,
                user_email=None,
                created_by=actor_user_id,
                db_session=session,
            )
            add_user_to_group(
                group_id=group["group_id"],
                user_id=user_id,
                created_by=actor_user_id,
                db_session=session,
            )
            token = create_token(
                generate_access_key(),
                user_id,
                created_by=actor_user_id,
                db_session=session,
            )
            created.append(
                {
                    "user_id": user_id,
                    "role": normalized_role,
                    "roles": [normalized_role],
                    "group_id": group["group_id"],
                    "group_name": group.get("group_name"),
                    "api_key": token["access_key"],
                }
            )
    return created


@dataclass(frozen=True)
class ApiKeyChange:
    """Keep the issued credential out of diagnostics and audit metadata."""

    user_id: str
    email: Optional[str]
    revoked_count: int
    api_key: Optional[str] = field(repr=False)

    def audit_details(self) -> Dict[str, Any]:
        return {
            "target_user_id": self.user_id,
            "target_email": self.email,
            "revoked_count": self.revoked_count,
        }

    def response_data(self) -> Dict[str, Any]:
        return {
            "user_id": self.user_id,
            "email": self.email,
            "api_key": self.api_key,
            "revoked_count": self.revoked_count,
        }


def refresh_user_api_key(
    *,
    actor_user_id: str,
    actor_tenant_id: str,
    actor_role: str | tuple[str, ...],
    user_id: Optional[str] = None,
    email: Optional[str] = None,
) -> ApiKeyChange:
    """Revoke all target keys and return one newly-created key."""
    _require_tenant_admin(actor_tenant_id, actor_role, "api_key:create")
    target = _resolve_target(actor_tenant_id, user_id, email)

    with get_db_session() as session:
        revoked_count = soft_delete_tokens_by_user(
            target["user_id"], actor_user_id, session
        )
        token = create_token(
            generate_access_key(),
            target["user_id"],
            created_by=actor_user_id,
            db_session=session,
        )

    return ApiKeyChange(
        user_id=target["user_id"],
        email=target.get("user_email"),
        revoked_count=revoked_count,
        api_key=token["access_key"],
    )


def revoke_user_api_keys(
    *,
    actor_user_id: str,
    actor_tenant_id: str,
    actor_role: str | tuple[str, ...],
    user_id: Optional[str] = None,
    email: Optional[str] = None,
) -> ApiKeyChange:
    """Soft-delete every active API key for a tenant user."""
    _require_tenant_admin(actor_tenant_id, actor_role, "api_key:create")
    target = _resolve_target(actor_tenant_id, user_id, email)
    revoked_count = soft_delete_tokens_by_user(target["user_id"], actor_user_id)
    if revoked_count == 0:
        raise NotFoundException("The target user has no active API key")
    return ApiKeyChange(
        user_id=target["user_id"],
        email=target.get("user_email"),
        revoked_count=revoked_count,
        api_key=None,
    )


def list_tenant_api_keys(
    *,
    actor_tenant_id: str,
    actor_role: str | tuple[str, ...],
    tenant_id: str,
    page: int = 1,
    page_size: int = 20,
    sort_order: str = "desc",
) -> Dict[str, Any]:
    """List active keys, with metadata-only access for observers and cross-tenant administrators."""
    can_view = has_permission(actor_role, "api_key:view")
    is_admin = is_tenant_admin(actor_role)
    is_observer = can_view and not is_admin
    if not is_observer:
        _require_tenant_admin(actor_tenant_id, actor_role, "api_key:create")
    cross_tenant = tenant_id != actor_tenant_id
    if cross_tenant and not is_super_admin(actor_role):
        raise NotFoundException("Tenant not found")
    result = list_active_tokens_by_tenant(tenant_id, page, page_size, sort_order)

    enrich_cas_usernames(result.get("items", []), {
        "owner_cas_username": "user_id", "creator_cas_username": "created_by",
    })
    owner_roles = {
        str(item.get("owner_role") or "") for item in result.get("items", [])
    }
    owner_role_names = role_names_for(sorted(role for role in owner_roles if role))
    for item in result.get("items", []):
        role = str(item.get("owner_role") or "")
        # Only custom roles need a display name here; built-in roles keep the
        # existing payload shape and are labelled by the frontend.
        if role in owner_role_names:
            item["owner_role_name"] = owner_role_names[role]
    if is_observer or cross_tenant:
        for item in result.get("items", []):
            item.pop("access_key", None)
    return result


def api_key_actor(user_id: str, tenant_id: str) -> dict:
    """Bind the complete tenant role set to the authenticated API-key actor."""
    return {
        "actor_user_id": user_id,
        "actor_tenant_id": tenant_id,
        "actor_role": get_user_role_by_tenant(user_id, tenant_id),
    }
