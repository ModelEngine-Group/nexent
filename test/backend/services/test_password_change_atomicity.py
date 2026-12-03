# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Password-change transaction atomicity regressions.

Exercises the real session context manager and the real password/session
write functions; only the database connection boundary is mocked, so the
commit/rollback evidence comes from the production transaction owner. The
defect these tests detect: each step used to commit independently, leaving
a new password (and revoked sessions) durable when a later step failed.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import jwt
import pytest
from sqlalchemy.dialects import postgresql

from contracts.errors.exceptions import AppException, TokenExpiredError, UnauthorizedError
from infrastructure.rdb import client as rdb_client
from management.services.permission.identity import authentication as auth
from management.services.permission.identity import local_session
from management.services.permission.identity import session as session_helpers
from management.utils.account_passwords import hash_password

SECRET = "synthetic-atomicity-signing-key-32-bytes"
USER_ID = "user-atomic"

ACCOUNT_UPDATE = "UPDATE nexent.user_account_t"
REVOKE_UPDATE = "UPDATE nexent.user_local_session_t SET revoked_at"
CLEANUP_DELETE = "DELETE FROM nexent.user_local_session_t"
SESSION_INSERT = "INSERT INTO nexent.user_local_session_t"


@pytest.fixture
def account():
    return {
        "user_id": USER_ID,
        "email": "user@example.com",
        "password_hash": hash_password("Password123"),
        "password_login_enabled": True,
        "delete_flag": "N",
        "token_version": 7,
    }


@pytest.fixture
def db(monkeypatch, account):
    """Route the real get_db_session to one recording mock session."""
    monkeypatch.setattr(auth, "require_active_account", lambda uid: account)
    for module in (local_session, session_helpers):
        monkeypatch.setattr(module, "JWT_SECRET", SECRET)
    monkeypatch.setattr(session_helpers, "DEBUG_JWT_EXPIRE_SECONDS", 0)
    session = MagicMock()
    session.execute.return_value.rowcount = 1
    factory = MagicMock(return_value=session)
    monkeypatch.setattr(rdb_client.db_client, "session_maker", factory)
    return SimpleNamespace(session=session, factory=factory)


def fail_statement(session, fragment):
    """Raise only for the statement containing fragment; others succeed."""

    def execute(statement, *args, **kwargs):
        if fragment in str(statement):
            raise RuntimeError(f"simulated database failure: {fragment}")
        return MagicMock(rowcount=1)

    session.execute.side_effect = execute


def executed_statements(session):
    return [str(call.args[0]) for call in session.execute.call_args_list]


@pytest.mark.asyncio
async def test_password_rotation_commits_all_writes_in_one_transaction(db, account):
    manager = MagicMock()
    manager.attach_mock(db.session, "session")

    result = await auth.update_password(USER_ID, "Password123", "NewPassword456")

    # One shared session: no step opens (or commits) an independent transaction.
    db.factory.assert_called_once_with()
    db.session.commit.assert_called_once_with()
    db.session.rollback.assert_not_called()
    db.session.close.assert_called_once_with()
    statements = executed_statements(db.session)
    assert len(statements) == 4
    assert ACCOUNT_UPDATE in statements[0]
    assert REVOKE_UPDATE in statements[1]
    assert CLEANUP_DELETE in statements[2]
    assert SESSION_INSERT in statements[3]
    # The single commit follows every write, and the response is returned only
    # after that commit succeeded.
    names = [entry[0] for entry in manager.mock_calls]
    assert names.count("session.execute") == 4
    assert names[-2:] == ["session.commit", "session.close"]

    update_statement = db.session.execute.call_args_list[0].args[0]
    compiled = update_statement.compile(dialect=postgresql.dialect())
    assert compiled.params["password_hash_1"] == account["password_hash"]
    assert "token_version=(nexent.user_account_t.token_version +" in str(compiled)
    insert_params = db.session.execute.call_args_list[3].args[1]
    assert insert_params["uid"] == USER_ID
    # Compare against the production digest helper instead of re-hashing the
    # refresh token here: SHA-256 is correct for a high-entropy token lookup
    # digest (not password storage), and calling the shared helper keeps the
    # test aligned with the implementation without tripping hashing linters.
    assert insert_params["digest"] == local_session._digest(result["refresh_token"])
    claims = jwt.decode(result["access_token"], SECRET, algorithms=["HS256"], audience="authenticated")
    assert claims["ver"] == account["token_version"] + 1
    assert claims["sid"].startswith("local:")


@pytest.mark.asyncio
async def test_new_session_insert_failure_rolls_back_password_and_revocation(db):
    fail_statement(db.session, SESSION_INSERT)

    with pytest.raises(RuntimeError, match="simulated database failure"):
        await auth.update_password(USER_ID, "Password123", "NewPassword456")

    # Before the fix the password UPDATE and the revocation had already
    # committed in their own transactions at this point. Now every write ran
    # on the single session that is rolled back without ever committing, so
    # the password hash and token_version stay unchanged, old session rows
    # keep revoked_at NULL, and no replacement session row persists.
    db.factory.assert_called_once_with()
    db.session.rollback.assert_called_once_with()
    db.session.commit.assert_not_called()
    db.session.close.assert_called_once_with()
    statements = executed_statements(db.session)
    assert len(statements) == 4
    assert ACCOUNT_UPDATE in statements[0]
    assert REVOKE_UPDATE in statements[1]
    assert SESSION_INSERT in statements[3]


@pytest.mark.asyncio
async def test_revocation_failure_rolls_back_password_change(db):
    fail_statement(db.session, REVOKE_UPDATE)

    with pytest.raises(RuntimeError, match="simulated database failure"):
        await auth.update_password(USER_ID, "Password123", "NewPassword456")

    db.factory.assert_called_once_with()
    db.session.rollback.assert_called_once_with()
    db.session.commit.assert_not_called()
    statements = executed_statements(db.session)
    assert len(statements) == 2
    assert ACCOUNT_UPDATE in statements[0]
    assert REVOKE_UPDATE in statements[1]
    assert not any(SESSION_INSERT in statement for statement in statements)


@pytest.mark.asyncio
async def test_cas_conflict_raises_without_revoking_or_issuing(db):
    db.session.execute.return_value.rowcount = 0

    with pytest.raises(UnauthorizedError, match="Credentials changed concurrently"):
        await auth.update_password(USER_ID, "Password123", "NewPassword456")

    db.factory.assert_called_once_with()
    db.session.rollback.assert_called_once_with()
    db.session.commit.assert_not_called()
    statements = executed_statements(db.session)
    assert len(statements) == 1
    assert ACCOUNT_UPDATE in statements[0]


@pytest.mark.asyncio
async def test_signing_failure_rolls_back_every_database_write(db, monkeypatch):
    # Token construction is pure computation inside the transaction; when it
    # fails, the password write, revocation and INSERT must all roll back.
    monkeypatch.setattr(session_helpers, "JWT_SECRET", "")

    with pytest.raises(TokenExpiredError, match="signing is not configured"):
        await auth.update_password(USER_ID, "Password123", "NewPassword456")

    db.factory.assert_called_once_with()
    db.session.rollback.assert_called_once_with()
    db.session.commit.assert_not_called()
    assert db.session.execute.call_count == 4


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "old_password,new_password,expected",
    [
        ("Password123", "weakpass", AppException),
        ("Password123", "Password123", AppException),
        ("WrongPassword1", "NewPassword456", UnauthorizedError),
    ],
)
async def test_rejected_requests_never_open_a_transaction(db, old_password, new_password, expected):
    with pytest.raises(expected):
        await auth.update_password(USER_ID, old_password, new_password)

    db.factory.assert_not_called()
    db.session.execute.assert_not_called()