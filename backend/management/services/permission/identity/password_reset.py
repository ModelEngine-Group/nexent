# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Reauthenticate administrators before replacing another account's password."""

import hmac
from datetime import UTC, datetime, timedelta

import jwt

from contracts.constants.constants import ASSET_OWNER_ROLE, SU_ROLES, TENANT_ADMIN_ROLES
from contracts.constants.environment import JWT_SECRET
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, ForbiddenError, NotFoundException, UnauthorizedError
from contracts.roles import has_any_role, roles_from_record
from infrastructure.rdb.client import get_db_session
from management.db.identity.account import change_password, get_account
from management.db.identity.local_session import revoke_local_sessions_by_user
from management.db.identity.membership import locked_members
from management.db.identity.user_tenant import get_user_tenant_by_user_id
from management.utils.account_passwords import (
    generate_temporary_password, hash_password, validate_password_strength, verify_login_password, verify_password,
)

_RESET_AUDIENCE = "nexent-admin-password-reset"
_ENTERPRISE_ACCOUNT = "Enterprise sign-in accounts do not have a password to reset"
_INVALID_PROOF = "Password reset verification expired or was already used"


def _signing_key() -> bytes:
    if not JWT_SECRET:
        raise RuntimeError("Password reset verification is not configured")
    return hmac.digest(JWT_SECRET.encode(), _RESET_AUDIENCE.encode(), "sha256")


def _check_scope(actor_id, target_id, actor_member, target_member):
    actor_roles = roles_from_record(actor_member)
    super_admin = has_any_role(actor_roles, SU_ROLES)
    if not super_admin and not has_any_role(actor_roles, TENANT_ADMIN_ROLES):
        raise ForbiddenError("Not authorized to reset passwords")
    if not target_member:
        raise NotFoundException("User not found")
    target_roles = roles_from_record(target_member)
    if actor_id == target_id or has_any_role(target_roles, SU_ROLES):
        raise ForbiddenError("This user's password cannot be reset")
    if not super_admin and (
        actor_member["tenant_id"] != target_member["tenant_id"]
        or has_any_role(target_roles, TENANT_ADMIN_ROLES | {ASSET_OWNER_ROLE})
    ):
        raise ForbiddenError("Not authorized to reset this user's password")


def _target_account(target_id, db_session=None):
    target = get_account(target_id, db_session)
    if not target:
        raise NotFoundException("User not found")
    if not target.get("password_login_enabled") or not target.get("password_hash"):
        raise AppException(ErrorCode.PROFILE_RESET_PASSWORD_UNAVAILABLE, _ENTERPRISE_ACCOUNT)
    return target


def verify_reset_actor(actor_id: str, target_id: str, session_id: str | None, password: str) -> str:
    """Return a short-lived proof tied to this actor, session and target revision."""
    _check_scope(actor_id, target_id, get_user_tenant_by_user_id(actor_id), get_user_tenant_by_user_id(target_id))
    actor = get_account(actor_id)
    if not verify_login_password(actor, password):
        raise AppException(ErrorCode.PROFILE_INVALID_CREDENTIALS)
    target = _target_account(target_id)
    return jwt.encode({
        "aud": _RESET_AUDIENCE,
        "exp": datetime.now(UTC) + timedelta(minutes=5),
        "sub": actor_id,
        "sid": session_id,
        "target": target_id,
        "actor_ver": actor["token_version"],
        "target_ver": target["token_version"],
    }, _signing_key(), algorithm="HS256")


def _decode_proof(proof, actor_id, target_id, session_id):
    try:
        claims = jwt.decode(proof, _signing_key(), audience=_RESET_AUDIENCE, algorithms=["HS256"],
                            options={"require": ["aud", "exp", "sub", "target", "actor_ver", "target_ver"]})
    except jwt.InvalidTokenError:
        raise ForbiddenError(_INVALID_PROOF) from None
    if claims["sub"] != actor_id or claims["target"] != target_id or claims.get("sid") != session_id:
        raise ForbiddenError(_INVALID_PROOF)
    return claims


def _check_revisions(claims, actor, target):
    if not actor or claims["actor_ver"] != actor["token_version"] or claims["target_ver"] != target["token_version"]:
        raise ForbiddenError(_INVALID_PROOF)


def propose_reset_password(actor_id: str, target_id: str, session_id: str | None, proof: str) -> str:
    claims = _decode_proof(proof, actor_id, target_id, session_id)
    _check_scope(actor_id, target_id, get_user_tenant_by_user_id(actor_id), get_user_tenant_by_user_id(target_id))
    _check_revisions(claims, get_account(actor_id), _target_account(target_id))
    return generate_temporary_password()


def reset_user_password(actor_id: str, target_id: str, session_id: str | None, proof: str, password: str) -> None:
    claims = _decode_proof(proof, actor_id, target_id, session_id)
    if not validate_password_strength(password):
        raise AppException(ErrorCode.PROFILE_PASSWORD_WEAK)

    with get_db_session() as db:
        members = locked_members(db, [actor_id, target_id])
        _check_scope(actor_id, target_id, members.get(actor_id), members.get(target_id))
        target = _target_account(target_id, db)
        _check_revisions(claims, get_account(actor_id, db), target)
        if verify_password(password, target["password_hash"]):
            raise AppException(ErrorCode.PROFILE_PASSWORD_SAME_AS_OLD)
        if not change_password(target_id, target["password_hash"], hash_password(password),
                               db_session=db, must_change_password=True, actor_id=actor_id):
            raise UnauthorizedError("Credentials changed concurrently")
        revoke_local_sessions_by_user(target_id, db_session=db)
