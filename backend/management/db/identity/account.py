# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Local account persistence and transaction-serialized identity uniqueness."""

from datetime import datetime
from uuid import uuid4

from sqlalchemy import func, select, text, update

from contracts.errors.exceptions import (
    AccountConflictError, ForbiddenError, InvalidUsernameError, UnauthorizedError, UsernameConflictError,
)
from contracts.roles import SPECIAL_ROLES, has_any_role, normalize_roles, roles_from_record
from permissions.roles import is_su_or_asset_owner
from management.utils.account_passwords import password_scheme
from infrastructure.rdb.client import get_db_session
from management.db.identity.membership import (
    check_admin_removal,
    lock_tenants,
    locked_members,
)
from management.db.identity.models import UserAccount, UserTenant
from infrastructure.rdb.orm import as_dict


def lock_account_keys(session, user_id: str, email: str | None) -> None:
    # Migration holds the exclusive form, avoiding one advisory lock per source
    # row while keeping online creation serialized against the full import.
    session.execute(text("SELECT pg_advisory_xact_lock_shared(hashtext('account-writers'))"))
    # Stable ordering prevents cross-key deadlocks between online writers.
    keys = {f"account-id:{user_id}"}
    if email is not None:
        keys.add(f"account-email:{email}")
    for key in sorted(keys):
        session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": key})


def _one(statement, db_session=None):
    with get_db_session(db_session) as session:
        rows = session.execute(statement).scalars().all()
        if len(rows) > 1:
            raise AccountConflictError("Ambiguous account identity")
        return _account_dict(rows[0]) if rows else None


def get_account(user_id: str, db_session=None):
    return _one(
        select(UserAccount).where(UserAccount.user_id == user_id, UserAccount.delete_flag == "N"),
        db_session,
    )


def get_account_by_email(email: str, db_session=None):
    return _one(
        select(UserAccount).where(
            UserAccount.user_email == str(email).strip().lower(),
            UserAccount.delete_flag == "N",
        ),
        db_session,
    )


def normalize_username(username: str) -> str:
    username = username.strip()
    if not 1 <= len(username) <= 100 or "@" in username or not username.isprintable():
        raise InvalidUsernameError("USERNAME_INVALID")
    return username


def lock_username_writes(session) -> None:
    # Take the migration lock before the username lock, and take the username
    # lock before acquiring individual account locks in every named write.
    session.execute(text("SELECT pg_advisory_xact_lock_shared(hashtext('account-writers'))"))
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext('account-usernames'))"))


def get_account_by_username(username: str, db_session=None):
    return _one(
        select(UserAccount).where(
            func.lower(UserAccount.username) == func.lower(username),
            UserAccount.username.is_not(None),
            UserAccount.delete_flag == "N",
        ),
        db_session,
    )


def username_keys(usernames: set[str], session) -> dict[str, str]:
    if not usernames:
        return {}
    # Use the database's case conversion for both batch duplicates and stored names.
    return dict(session.execute(
        text("SELECT name, lower(name) FROM unnest(CAST(:names AS varchar[])) AS input(name)"),
        {"names": sorted(usernames)},
    ).all())


def username_owners(keys: set[str], session) -> dict[str, str]:
    if not keys:
        return {}
    username_key = func.lower(UserAccount.username)
    return dict(session.execute(
        select(username_key, UserAccount.user_id).where(
            username_key.in_(keys), UserAccount.username.is_not(None), UserAccount.delete_flag == "N",
        )
    ).all())


def update_account_username(user_id: str, username: str, db_session=None) -> str:
    username = normalize_username(username)
    with get_db_session(db_session) as session:
        lock_username_writes(session)
        owner = get_account_by_username(username, session)
        if owner and owner["user_id"] != user_id:
            raise UsernameConflictError("USERNAME_ALREADY_EXISTS")
        result = session.execute(
            update(UserAccount)
            .where(UserAccount.user_id == user_id, UserAccount.delete_flag == "N")
            .values(username=username, updated_by=user_id, update_time=datetime.utcnow())
        )
        if not result.rowcount:
            raise UnauthorizedError("Account is unavailable")
    return username


def create_account(
    email: str | None, password_hash=None, *, user_id=None, db_session=None, api_only=False, created_by=None,
    must_change_password=False, username=None,
):
    """Create a login identity or an explicitly passwordless, email-free API identity."""
    user_id = user_id or str(uuid4())
    if api_only and (email is not None or password_hash is not None or username is not None):
        raise ValueError("API-only accounts cannot have login credentials")
    username = normalize_username(username) if username is not None else None
    email = None if api_only else str(email or "").strip().lower()
    if not api_only and (
        not email or len(email) > 255 or email.count("@") != 1 or any(character.isspace() for character in email)
    ):
        raise ValueError("Invalid account email")
    with get_db_session(db_session) as session:
        if username is not None:
            lock_username_writes(session)
        lock_account_keys(session, user_id, email)
        if get_account(user_id, session) or (email is not None and get_account_by_email(email, session)):
            raise AccountConflictError("Email already exists")
        if username is not None and get_account_by_username(username, session):
            raise UsernameConflictError("USERNAME_ALREADY_EXISTS")
        metadata = {"api_only": True} if api_only else {}
        account = UserAccount(
            user_id=user_id,
            user_email=email,
            username=username,
            user_roles=[],
            password_hash=password_hash,
            password_hash_scheme=password_scheme(password_hash) if password_hash else None,
            password_login_enabled=bool(password_hash),
            must_change_password=must_change_password,
            token_version=0,
            email_confirmed_at=None if api_only else datetime.utcnow(),
            created_by=created_by or user_id,
            updated_by=created_by or user_id,
            delete_flag="N",
            source_metadata=metadata,
        )
        session.add(account)
        session.flush()
        return _account_dict(account)


def delete_account(user_id: str, db_session=None):
    with get_db_session(db_session) as session:
        # Read roles off the account row, never off locked_members(): a tenant
        # cascade soft-deletes every membership before reaching this point, so
        # membership-derived roles are already empty here.
        account = get_account(user_id, session)
        if account and is_su_or_asset_owner(roles_from_record(account)):
            raise ForbiddenError("Special identities are not deletable through tenant or user cleanup")
        tenant_ids = session.scalars(
            select(UserTenant.tenant_id).where(UserTenant.user_id == user_id, UserTenant.delete_flag == "N")
        ).all()
        lock_tenants(session, tenant_ids)
        member = locked_members(session, [user_id]).get(user_id)
        if member:
            check_admin_removal(session, member, roles_from_record(member), ())
        session.execute(
            update(UserAccount)
            .where(UserAccount.user_id == user_id, UserAccount.delete_flag == "N")
            .values(
                delete_flag="Y",
                token_version=UserAccount.token_version + 1,
                password_hash=None,
                password_login_enabled=False,
                updated_by=user_id,
                update_time=datetime.utcnow(),
            )
        )


def change_password(
    user_id: str, expected_hash: str, password_hash: str, *,
    db_session=None, must_change_password: bool = False, actor_id: str | None = None,
):
    """Compare-and-swap prevents overwriting a concurrent password change.

    An optional caller-owned db_session joins the update to a wider
    transaction (password change plus session rotation); the caller then
    owns commit and rollback.
    """
    with get_db_session(db_session) as session:
        result = session.execute(
            update(UserAccount)
            .where(
                UserAccount.user_id == user_id,
                UserAccount.password_hash == expected_hash,
                UserAccount.delete_flag == "N",
            )
            .values(
                password_hash=password_hash,
                password_hash_scheme=password_scheme(password_hash),
                password_login_enabled=True,
                must_change_password=must_change_password,
                token_version=UserAccount.token_version + 1,
                updated_by=actor_id or user_id,
                update_time=datetime.utcnow(),
            )
        )
        return result.rowcount == 1


def _account_dict(account):
    result = as_dict(account)
    roles = normalize_roles(result.get("user_roles"), allow_empty=True)
    result["roles"] = list(roles)
    result["user_role"] = roles[0] if roles else None
    # Existing HTTP/service contracts still expose the established email key.
    result["email"] = result.get("user_email")
    return result


def set_account_profile(user_id, role, email, actor, session, *, roles=None):
    account = get_account(user_id, session)
    if not account:
        raise AccountConflictError("Account profile is missing; run the account schema migration first")
    assigned = normalize_roles(role if roles is None else roles)
    values = {
        "user_roles": list(assigned),
        "updated_by": actor,
        "update_time": datetime.utcnow(),
    }
    if email is not None:
        email = str(email).strip().lower()
        lock_account_keys(session, user_id, email)
        existing = get_account_by_email(email, session)
        if existing and existing["user_id"] != user_id:
            raise AccountConflictError("Email already exists")
        values["user_email"] = email
    session.execute(
        update(UserAccount).where(UserAccount.user_id == user_id, UserAccount.delete_flag == "N").values(**values)
    )
