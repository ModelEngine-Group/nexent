# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Native auth orchestration unit regressions with isolated persistence."""

from contextlib import nullcontext
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import jwt
import pytest

from contracts.errors.exceptions import AppException, UnauthorizedError, TenantResourceLimitError
from management.utils.account_passwords import hash_password
from management.services.permission.identity import registration
from management.db.models import TenantInvitationCode
from management.services.permission.identity import authentication as auth
from management.services.permission.identity import session as helpers


@pytest.fixture
def account():
    return {
        "user_id": "user-native",
        "email": "user@example.com",
        "password_hash": hash_password("Password123"),
        "password_login_enabled": True,
        "delete_flag": "N",
        "token_version": 0,
        "email_confirmed_at": datetime.now(),
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("by_username", [False, True])
async def test_native_signin_checks_password_and_local_membership(monkeypatch, account, by_username):
    monkeypatch.setattr(auth, "get_account_by_email", lambda email: account)
    username_lookup = MagicMock(return_value=account)
    monkeypatch.setattr(auth, "get_account_by_username", username_lookup)
    monkeypatch.setattr(auth, "require_active_account", lambda uid: account)
    monkeypatch.setattr(
        auth, "get_user_tenant_by_user_id", lambda uid: {"user_role": "DEV"}
    )
    monkeypatch.setattr(
        auth,
        "build_token_response",
        lambda uid, version: {"access_token": "signed", "refresh_token": "new-refresh"},
    )
    email = None if by_username else "USER@example.com"
    identifier = {"username": "  Example User "} if by_username else {}
    data = await auth.signin_user(email, "Password123", **identifier)
    if by_username:
        username_lookup.assert_called_once_with("Example User")
    else:
        username_lookup.assert_not_called()
    assert data["data"]["user"] == {
        "id": "user-native",
        "email": "user@example.com",
        "role": "DEV",
        "roles": ["DEV"],
        "must_change_password": False,
    }
    assert data["data"]["session"]["refresh_token"] == "new-refresh"
    with pytest.raises(UnauthorizedError):
        await auth.signin_user(email, "wrong", **identifier)
    monkeypatch.setattr(auth, "get_user_tenant_by_user_id", lambda uid: None)
    with pytest.raises(UnauthorizedError):
        await auth.signin_user(email, "Password123", **identifier)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field,value", [("password_login_enabled", False), ("email_confirmed_at", None)]
)
async def test_native_signin_rejects_unavailable_password_identity(
    monkeypatch, account, field, value
):
    account[field] = value
    monkeypatch.setattr(auth, "get_account_by_email", lambda email: account)
    with pytest.raises(UnauthorizedError):
        await auth.signin_user("user@example.com", "Password123")


@pytest.mark.asyncio
async def test_registration_account_and_membership_share_transaction(monkeypatch, account):

    session = MagicMock()
    invite = TenantInvitationCode(invitation_id=1, tenant_id="t", roles=["USER"],
                                  code_type="USER_INVITE", status="IN_USE", capacity=2, group_ids="")
    create = MagicMock(return_value=account)
    member = MagicMock(return_value={"tenant_id": "t", "roles": ["USER"]})
    monkeypatch.setattr(registration, "get_db_session", lambda: nullcontext(session))
    monkeypatch.setattr(registration, "query_invitation_by_code", lambda code: {"tenant_id": "t"})
    monkeypatch.setattr(registration, "locked_invitation", lambda *args: invite)
    monkeypatch.setattr(registration, "invitation_usage", lambda *args: 0)
    monkeypatch.setattr(registration, "create_account", create)
    monkeypatch.setattr(registration, "insert_user_tenant", member)
    created, membership = registration.register_invited_account("user@example.com", "encoded", " invite ")
    assert created is account
    assert membership == {"tenant_id": "t", "roles": ["USER"]}
    assert create.call_args.kwargs["db_session"] is session
    assert member.call_args.kwargs["db_session"] is session
    member.side_effect = TenantResourceLimitError("limit reached")
    with pytest.raises(TenantResourceLimitError):
        registration.register_invited_account("user@example.com", "encoded", "INVITE")


@pytest.mark.asyncio
async def test_password_change_verifies_old_hash_and_detects_concurrent_updates(
    monkeypatch, account
):
    monkeypatch.setattr(auth, "require_active_account", lambda uid: account)
    # The orchestration owns one transaction; every collaborator must join it.
    session = MagicMock()
    connect = MagicMock(return_value=nullcontext(session))
    monkeypatch.setattr(auth, "get_db_session", connect)
    update = MagicMock(return_value=True)
    monkeypatch.setattr(auth, "change_password", update)
    revoke = MagicMock()
    monkeypatch.setattr(auth, "revoke_local_sessions_by_user", revoke)
    issued = {"access_token": "fresh", "refresh_token": "fresh-refresh", "expires_at": 4242}
    issue = MagicMock(return_value=issued)
    monkeypatch.setattr(auth, "build_token_response", issue)
    with pytest.raises(UnauthorizedError):
        await auth.update_password("user-native", "wrong", "NewPassword456")
    connect.assert_not_called()
    update.assert_not_called()
    revoke.assert_not_called()
    issue.assert_not_called()
    result = await auth.update_password("user-native", "Password123", "NewPassword456")
    assert result is issued
    assert update.call_args.args[1] == account["password_hash"]
    assert "NewPassword456" not in update.call_args.args[2]
    # Every old session row (current client and other devices) is revoked
    # before the replacement session is issued with the bumped version, and
    # all three writes join the single caller-owned session.
    assert update.call_args.kwargs["db_session"] is session
    revoke.assert_called_once_with("user-native", db_session=session)
    issue.assert_called_once_with("user-native", account["token_version"] + 1, db_session=session)
    connect.assert_called_once_with()
    update.return_value = False
    revoke.reset_mock()
    issue.reset_mock()
    with pytest.raises(UnauthorizedError):
        await auth.update_password("user-native", "Password123", "NewPassword456")
    revoke.assert_not_called()
    issue.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("failing_step", ["revoke", "issue"])
async def test_password_change_rolls_back_every_write_when_a_later_step_fails(
    monkeypatch, account, failing_step
):
    """A mid-transaction failure must not leave a committed password change.

    The real get_db_session scope rolls back and re-raises when the body
    throws; this test drives update_password through that real scope with a
    mock session, so a failing revoke/issue proves the password write is
    rolled back together with the session writes (review finding on PR #4549).
    """
    from contextlib import contextmanager

    monkeypatch.setattr(auth, "require_active_account", lambda uid: account)
    session = MagicMock()
    entered = {"commit": 0, "rollback": 0}

    @contextmanager
    def real_scope(db_session=None):
        # Mirror infrastructure.rdb.client.get_db_session semantics for an
        # owned session: commit on clean exit, rollback + re-raise on error.
        try:
            yield session
            entered["commit"] += 1
        except Exception:
            entered["rollback"] += 1
            raise

    monkeypatch.setattr(auth, "get_db_session", real_scope)
    update = MagicMock(return_value=True)
    monkeypatch.setattr(auth, "change_password", update)
    revoke = MagicMock()
    issue = MagicMock(return_value={"access_token": "fresh"})
    if failing_step == "revoke":
        revoke.side_effect = RuntimeError("session store write failed")
    else:
        issue.side_effect = RuntimeError("session insert failed")
    monkeypatch.setattr(auth, "revoke_local_sessions_by_user", revoke)
    monkeypatch.setattr(auth, "build_token_response", issue)

    with pytest.raises(RuntimeError):
        await auth.update_password("user-native", "Password123", "NewPassword456")

    # The password write joined the same session and the scope rolled back;
    # nothing was committed, so the old credentials remain usable.
    assert update.call_args.kwargs["db_session"] is session
    assert entered["rollback"] == 1
    assert entered["commit"] == 0
    if failing_step == "issue":
        revoke.assert_called_once_with("user-native", db_session=session)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "new_password,error_code",
    [
        ("weakpass", "PROFILE_PASSWORD_WEAK"),
        ("Password123", "PROFILE_PASSWORD_SAME_AS_OLD"),
    ],
)
async def test_password_change_rejects_weak_or_unchanged_password_without_session_rotation(
    monkeypatch, account, new_password, error_code
):
    from contracts.errors.codes import ErrorCode

    monkeypatch.setattr(auth, "require_active_account", lambda uid: account)
    connect = MagicMock()
    monkeypatch.setattr(auth, "get_db_session", connect)
    update = MagicMock(return_value=True)
    monkeypatch.setattr(auth, "change_password", update)
    revoke = MagicMock()
    monkeypatch.setattr(auth, "revoke_local_sessions_by_user", revoke)
    issue = MagicMock()
    monkeypatch.setattr(auth, "build_token_response", issue)
    with pytest.raises(AppException) as exc_info:
        await auth.update_password("user-native", "Password123", new_password)
    assert exc_info.value.error_code == getattr(ErrorCode, error_code)
    connect.assert_not_called()
    update.assert_not_called()
    revoke.assert_not_called()
    issue.assert_not_called()


def test_jwt_signature_type_and_account_revision(monkeypatch, account):
    import importlib
    user_account_db = importlib.import_module("management.db.identity.account")

    monkeypatch.setattr(
        helpers, "JWT_SECRET", "native-auth-unit-secret-at-least-32-bytes"
    )
    monkeypatch.setattr(helpers, "JWT_ISSUER", "nexent-unit")
    monkeypatch.setattr(user_account_db, "get_account", lambda uid: account)
    token = helpers.generate_session_jwt(account["user_id"])
    assert helpers._decode_jwt_token(token)["sub"] == account["user_id"]
    claims = jwt.decode(token, options={"verify_signature": False})
    for field, value in [
        ("iss", "another-system"),
        ("aud", "nexent-runtime"),
        ("ver", 1),
    ]:
        wrong = jwt.encode(
            dict(claims, **{field: value}), helpers.JWT_SECRET, algorithm="HS256"
        )
        with pytest.raises(UnauthorizedError):
            helpers._decode_jwt_token(wrong)
    account["delete_flag"] = "Y"
    with pytest.raises(UnauthorizedError):
        helpers._decode_jwt_token(token)


@pytest.mark.asyncio
async def test_legacy_refresh_never_mints_a_local_jwt(monkeypatch):
    from management.services.permission.identity import local_session

    monkeypatch.setattr(local_session, "JWT_SECRET", "test-jwt-signing-key-with-32-bytes")
    with pytest.raises(UnauthorizedError):
        await auth.refresh_user_token("Bearer old", "old-refresh".ljust(40, "x"))


def test_password_policy_enforces_hashing_byte_limit():
    assert not auth.validate_password_strength("Aa1" + "a" * 1024)


@pytest.mark.asyncio
async def test_local_health_reports_unavailable_configuration_or_store(monkeypatch):
    monkeypatch.setattr(auth, "JWT_SECRET", "")
    with pytest.raises(ConnectionError):
        await auth.check_auth_service_health()
    monkeypatch.setattr(auth, "JWT_SECRET", "configured")
    monkeypatch.setattr(auth, "get_db_session", MagicMock(side_effect=RuntimeError("store offline")))
    with pytest.raises(ConnectionError):
        await auth.check_auth_service_health()
