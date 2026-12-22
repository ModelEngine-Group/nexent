# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging
from typing import Any, Dict, List, Optional

from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.orm import as_dict
from pydantic import EmailStr
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from contracts.constants.constants import (
    ADMIN_INVITE_CODE_TYPE,
    ASSET_OWNER_SIGNUP_USE_OAUTH_DETAIL,
    INVITATION_REGISTRATION_DISABLED_DETAIL,
)
from contracts.constants.constants import (
    ASSET_OWNER_ROLE as ASSET_OWNER_ROLE,
)
from contracts.constants.environment import INVITE_CODE, JWT_SECRET
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import (
    AppException,
    IncorrectInviteCodeException,
    InvalidUsernameError,
    NoInviteCodeException,
    UnauthorizedError,
    ValidationError,
)
from contracts.access.roles import (
    has_any_role,
    invitation_roles,
    primary_role,
    roles_from_record,
)
from permission.authentication.session import (
    get_current_user_id,
    require_active_account,
    resolve_tenant_id_from_user_tenant_record,
)
from management.services.identity.local_session import issue_local_session, rotate_local_session
from management.utils.account_passwords import hash_password, validate_password_strength, verify_login_password, verify_password
from infrastructure.rdb.client import get_db_session
from management.db.identity.account import (
    change_password,
    get_account_by_email,
    get_account_by_username,
    normalize_username,
    update_account_username,
)
from management.db.identity.custom_role import role_names_for
from management.db.identity.group import query_group_ids_by_user
from management.db.identity.local_session import revoke_local_sessions_by_user
from management.db.identity.oauth_account import list_oauth_accounts_by_user_id
from management.db.identity.token import (
    create_token as create_token_record,
)
from management.db.identity.token import (
    delete_token as delete_token_record,
)
from management.db.identity.token import (
    generate_access_key,
    mask_access_key,
    soft_delete_tokens_by_user,
)
from management.db.identity.token import (
    list_tokens_by_user as list_tokens_by_user_record,
)
from infrastructure.rdb.membership import get_user_tenant_by_user_id
from management.db.identity.user_tenant import insert_user_tenant
from management.db.models import RolePermission, UserAccount
from management.services.permission.asset_owner import (
    filter_accessible_routes_for_asset_owner_feature,
    require_asset_owner_enabled,
)
from management.services.identity.groups import add_user_to_groups
from management.services.identity.invitations import (
    check_invitation_available,
    get_invitation_by_code,
    is_invitation_enabled,
)
from management.services.identity.registration import (
    register_invited_account,
)
from permission.authentication.session import (
    require_active_account,
    resolve_tenant_id_from_user_tenant_record,
)
from management.services.skill.transfer import init_skill_list_for_tenant
from management.services.tool.configuration import init_tool_list_for_tenant
from management.utils.account_passwords import hash_password, verify_password
from permission.authorization.catalog.tab_visibility import effective_hidden_tabs
from permission.authorization.rbac import permissions_for_roles
from permission.authorization.roles import is_asset_owner, is_tenant_admin
from management.services.identity.local_session import issue_local_session, rotate_local_session


logging.getLogger("user_management_service").setLevel(logging.INFO)


def get_provider_username(user_id: str, provider: str) -> Optional[str]:
    """Return a non-empty username stored for a linked authentication provider."""
    try:
        accounts = list_oauth_accounts_by_user_id(user_id)
    except Exception as e:
        logging.warning(
            "Failed to load %s username for user %s: %s", provider, user_id, e
        )
        return None

    for account in accounts:
        if account.get("provider") != provider:
            continue
        username = str(account.get("provider_username") or "").strip()
        if username:
            return username
    return None


def build_token_response(user_id: str, token_version: int | None = None, *, db_session=None) -> dict:
    return issue_local_session(user_id, token_version, db_session=db_session)


async def check_auth_service_health():
    if not JWT_SECRET:
        raise ConnectionError("JWT signing is not configured")
    try:
        with get_db_session() as session:
            session.execute(select(UserAccount.account_id).limit(1))
    except Exception as exc:
        raise ConnectionError("Local account store is unavailable") from exc


async def signup_user_with_invitation(email: EmailStr, password: str,
                                      invite_code: Optional[str] = None,
                                      auto_login: Optional[bool] = True, *, username: str | None = None):
    """Create local account, tenant roles, groups and invitation usage atomically."""
    if not isinstance(invite_code, str) or not invite_code.strip():
        raise ValidationError("INVITE_CODE_REQUIRED")
    if not validate_password_strength(password):
        raise AppException(ErrorCode.PROFILE_PASSWORD_WEAK, "Password is too weak")
    invitation = get_invitation_by_code(invite_code.strip().upper())
    if not invitation:
        raise IncorrectInviteCodeException("Invitation is unavailable")
    if not is_invitation_enabled() and invitation.get("code_type") != ADMIN_INVITE_CODE_TYPE:
        raise ValidationError(INVITATION_REGISTRATION_DISABLED_DETAIL)
    if is_asset_owner(invitation_roles(invitation)):
        require_asset_owner_enabled()
        raise ValidationError(ASSET_OWNER_SIGNUP_USE_OAUTH_DETAIL)
    username_fields = {"username": normalize_username(username)} if username is not None else {}
    account, member = register_invited_account(email, hash_password(password), invite_code, **username_fields)
    user_id, tenant_id = account["user_id"], member["tenant_id"]
    await init_tool_list_for_tenant(tenant_id, user_id)
    await init_skill_list_for_tenant(tenant_id, user_id)
    roles = roles_from_record(member)
    return {"user": {"id": user_id, "email": account["email"], "role": primary_role(roles), "roles": list(roles)},
            "session": build_token_response(user_id) if auto_login else None, "registration_type": "user"}


async def verify_invite_code(invite_code):
    logging.info(
        "detect admin registration request, start verifying invite code")
    logging.info(f"The INVITE_CODE obtained from contracts.constants.environment: {INVITE_CODE}")
    if not INVITE_CODE:
        logging.error("please check the INVITE_CODE environment variable")
        raise NoInviteCodeException(
            "The system has not configured the admin invite code, please contact technical support")
    logging.info(f"User provided invite code: {invite_code}")
    if not invite_code:
        logging.warning("User did not provide invite code")
        raise IncorrectInviteCodeException("Please enter the invite code")
    if invite_code != INVITE_CODE:
        logging.warning(
            f"Admin invite code verification failed: user provided='{invite_code}', system configured='{INVITE_CODE}'")
        raise IncorrectInviteCodeException(
            "Please enter the correct admin invite code")
    logging.info("Admin invite code verification successful")


async def signin_user(email: EmailStr | None, password: str, *, username: str | None = None):
    if username is None:
        account = get_account_by_email(email)
    else:
        try:
            account = get_account_by_username(normalize_username(username))
        except InvalidUsernameError:
            raise UnauthorizedError("Invalid credentials") from None
    if not verify_login_password(account, password):
        raise UnauthorizedError("Email or password error")
    require_active_account(account["user_id"])
    membership = get_user_tenant_by_user_id(account["user_id"])
    if not membership:
        raise UnauthorizedError("No active tenant relationship")
    if is_asset_owner(roles_from_record(membership)):
        require_asset_owner_enabled()
    signin_roles = list(roles_from_record(membership))
    signin_tenant = resolve_tenant_id_from_user_tenant_record(membership)
    return {"message": "Login successful", "data": {
        "user": {"id": account["user_id"], "email": account["email"], "role": membership["user_role"],
                 "roles": signin_roles, "role_names": role_names_for(signin_roles),
                 "permissions": sorted(permissions_for_roles(signin_roles, signin_tenant)),
                 "must_change_password": bool(account.get("must_change_password"))},
        "session": build_token_response(account["user_id"], account["token_version"]),
    }}


async def update_own_username(user_id: str, username: str) -> str:
    """Update the account selected by the authenticated session."""
    return await run_in_threadpool(update_account_username, user_id, username)


async def refresh_user_token(authorization, refresh_token: str, request_id: str | None = None):
    return await run_in_threadpool(rotate_local_session, authorization, refresh_token, request_id)


async def get_user_info(user_id: str) -> Optional[Dict[str, Any]]:
    """
    Get user information including user ID, group IDs, tenant ID, user role, permissions, and accessible routes.
    All information is retrieved from PostgreSQL database.

    Args:
        user_id (str): User ID to query

    Returns:
        Optional[Dict[str, Any]]: User information dictionary containing:
            - user: User object with user_id, group_ids, tenant_id, user_email, user_role, permissions, accessiblePages
        Returns None if user not found
    """
    try:
        # Get user tenant relationship
        user_tenant = get_user_tenant_by_user_id(user_id)
        if not user_tenant:
            logging.warning("User has no active tenant membership")
            return None

        tenant_id = resolve_tenant_id_from_user_tenant_record(user_tenant)
        user_role = user_tenant["user_role"]
        user_email = user_tenant["user_email"]
        roles = list(roles_from_record(user_tenant))
        username = (user_tenant.get("display_name") or "").strip()

        # Get group IDs
        group_ids = query_group_ids_by_user(user_id)

        # Get user permissions directly from database; super admins hold the
        # whole catalog without recorded rows.
        with get_db_session() as session:
            must_change_password = session.scalar(
                select(UserAccount.must_change_password).where(
                    UserAccount.user_id == user_id, UserAccount.delete_flag == "N",
                )
            )
            permission_records = session.query(RolePermission).filter(
                RolePermission.user_role.in_(roles)
            ).all()
            permissions = [as_dict(record) for record in permission_records]

        permissions_data = format_role_permissions(permissions)
        granted_permissions = sorted(permissions_for_roles(roles, tenant_id))

        return {
            "user": {
                "user_id": user_id,
                "group_ids": group_ids,
                "tenant_id": tenant_id,
                "user_email": user_email,
                **({"username": username} if username else {}),
                "user_role": user_role,
                "roles": roles,
                "role_names": role_names_for(roles),
                "permissions": granted_permissions,
                "accessiblePages": permissions_data["accessiblePages"],
                "hiddenTabs": effective_hidden_tabs(permissions),
                "must_change_password": must_change_password is True,
            }
        }

    except Exception as e:
        logging.error(
            f"Failed to get user info for user {user_id}: {str(e)}")
        return None


_FIXED_MENU_ROUTES = ("/workbench", "/newchat", "/agent-tasks")


def format_role_permissions(permissions: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    """
    Format role permissions into permissions and accessiblePages lists.

    - permissions: List of permission strings (permission_type:permission_subtype for RESOURCE category)
    - accessiblePages: Stored LEFT_NAV_MENU identifiers, resolved into routes by the frontend

    Args:
        permissions (List[Dict[str, Any]]): Raw permission records from database

    Returns:
        Dict[str, List[str]]: Dictionary containing permissions and accessiblePages lists
    """
    formatted_permissions = []
    accessible_pages = []

    for perm in permissions:
        permission_category = perm.get("permission_category", "")
        permission_type = perm.get("permission_type", "")
        permission_subtype = perm.get("permission_subtype", "")

        if permission_category == "RESOURCE" and permission_type and permission_subtype:
            # Normalize to lower-case "type:subtype" so backend RBAC, frontend
            # Can checks, and user info responses share one permission format.
            formatted_permissions.append(
                f"{permission_type}:{permission_subtype}".lower())
        elif permission_type == "LEFT_NAV_MENU" and permission_subtype:
            # The frontend owns page identifier to route resolution.
            accessible_pages.append(permission_subtype)

    accessible_pages = filter_accessible_routes_for_asset_owner_feature(
        accessible_pages
    )
    # Workbench, agent chat and auto tasks are fixed entries for every role.
    accessible_pages = list(dict.fromkeys(list(accessible_pages) + list(_FIXED_MENU_ROUTES)))

    return {
        "permissions": list(dict.fromkeys(formatted_permissions)),
        "accessiblePages": list(dict.fromkeys(accessible_pages)),
    }


# -----------------------------
# Token Management
# -----------------------------

def create_token(user_id: str) -> Dict[str, Any]:
    """Create a new API token for the specified user.

    Args:
        user_id: The user ID who owns this token.

    Returns:
        Dictionary containing the API token information including token_id.
    """

    access_key = generate_access_key()
    with get_db_session() as session:
        soft_delete_tokens_by_user(user_id, user_id, session)
        token = create_token_record(access_key, user_id, created_by=user_id, db_session=session)
    return {
        **token,
        # The list endpoint returns the same pair, so a client renders the mask
        # and copies the complete key consistently right after a refresh.
        "masked_access_key": mask_access_key(token["access_key"]),
        "can_copy": True,
    }


def list_tokens_by_user(user_id: str, actor_role: str) -> List[Dict[str, Any]]:
    """List all tokens for the specified user.

    Args:
        user_id: The user ID to query token pairs for.
        actor_role: Role of the authenticated user requesting the list.

    Returns:
        List of token information. Display and copy are separate fields:
        ``masked_access_key`` is the masked value every client renders, and
        ``access_key`` holds the stored key only for roles whose
        ``can_copy`` is True. Copying therefore yields the complete key while
        other roles keep seeing a masked, non-copyable value.
    """
    can_copy = is_tenant_admin(actor_role)
    # The persistence layer masks access keys by default, so the stored value is
    # requested here and role-based exposure below stays the single decision
    # point. Requesting the mask instead made can_copy True while the value was
    # already masked, so copying produced "nexent****11bb".
    tokens = list_tokens_by_user_record(user_id, mask=False)

    result: List[Dict[str, Any]] = []
    for token in tokens:
        masked_access_key = mask_access_key(token["access_key"])
        result.append({
            **token,
            # A copy-capable role receives the stored key, every other role
            # receives the masked value, and masked_access_key is what clients
            # display either way.
            "access_key": token["access_key"] if can_copy else masked_access_key,
            "masked_access_key": masked_access_key,
            "can_copy": can_copy,
        })
    return result


def delete_token(token_id: int, user_id: str) -> bool:
    """Soft delete a token.

    Args:
        token_id: The token ID to delete.
        user_id: The user ID who owns this token (for authorization).

    Returns:
        True if the token was deleted, False if not found or not owned by user.
    """
    return delete_token_record(token_id, user_id)


# -----------------------------
# Password Management
# -----------------------------

async def update_password(user_id: str, old_password: str, new_password: str) -> dict:
    """Update user password with old password verification.

    This method first re-authenticates the user with their old password,
    then updates to the new password. The password change bumps token_version,
    which invalidates every previously issued access token. To keep the current
    client signed in, all existing session rows are revoked and one fresh
    session carrying the new token_version is issued for the caller. The three
    writes share one transaction, so a failure while revoking or issuing rolls
    back the password change too and leaves the old credentials usable.

    Args:
        user_id: The user ID to update password for.
        old_password: The current password for verification.
        new_password: The new password to set.

    Returns:
        A fresh local session dict for the current client.

    Raises:
        UnauthorizedError: If old password is incorrect.
        AppException (PROFILE_PASSWORD_WEAK): If new password does not meet requirements.
        AppException (PROFILE_PASSWORD_SAME_AS_OLD): If new password is the same as old password.
    """
    if not validate_password_strength(new_password):
        raise AppException(ErrorCode.PROFILE_PASSWORD_WEAK)

    if old_password == new_password:
        raise AppException(ErrorCode.PROFILE_PASSWORD_SAME_AS_OLD)

    account = require_active_account(user_id)
    if not account["password_login_enabled"] or not verify_password(old_password, account.get("password_hash") or ""):
        raise UnauthorizedError("Invalid old password")
    new_hash = hash_password(new_password)
    # The password write, old-session revocation and replacement-session
    # issuance share one transaction. A failure in any step rolls back all of
    # them, so the old password stays valid and no session is left revoked
    # without a usable replacement.
    with get_db_session() as session:
        if not change_password(user_id, account["password_hash"], new_hash, db_session=session):
            raise UnauthorizedError("Credentials changed concurrently; please log in again")
        # The compare-and-swap above matched the hash read with this account, so a
        # successful update advanced token_version exactly once. Revoke every old
        # session row (current client and other devices), then issue the replacement
        # session for the current client only.
        revoke_local_sessions_by_user(user_id, db_session=session)
        response = build_token_response(user_id, account["token_version"] + 1, db_session=session)
    # get_db_session commits on exit; only a committed rotation is returned.
    return response
