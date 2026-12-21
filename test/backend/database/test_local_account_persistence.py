# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Account persistence contracts with only the database connection isolated."""

from contextlib import nullcontext
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from sqlalchemy.dialects import postgresql

from contracts.errors.exceptions import AccountConflictError, ForbiddenError, InvalidUsernameError, UsernameConflictError
from contracts.access.roles import SPECIAL_ROLES
from management.utils.account_passwords import hash_password
from management.db.identity import account
from management.db.models import UserAccount


@pytest.fixture
def session(mocker):
    session = MagicMock()
    mocker.patch.object(account, "get_db_session", side_effect=lambda existing=None: nullcontext(existing or session))
    session.execute.return_value.scalars.return_value.all.return_value = []
    return session


def compiled(statement):
    return statement.compile(dialect=postgresql.dialect())


def test_account_locks_serialize_import_and_use_stable_identity_order(session):
    account.lock_account_keys(session, "identity", "user@example.com")
    calls = session.execute.call_args_list
    assert "pg_advisory_xact_lock_shared" in str(calls[0].args[0])
    assert [call.args[1]["key"] for call in calls[1:]] == [
        "account-email:user@example.com", "account-id:identity",
    ]


@pytest.mark.parametrize("lookup,value,field", [
    (account.get_account, "identity", "user_id"),
    (account.get_account_by_email, " User@Example.COM ", "user_email"),
])
def test_account_lookup_returns_active_row_with_normalized_identity(session, lookup, value, field):
    session.execute.return_value.scalars.return_value.all.return_value = [
        UserAccount(user_id="identity", user_email="user@example.com")
    ]
    result = lookup(value, session)
    assert result["user_id"] == "identity"
    assert result["email"] == "user@example.com"
    query = compiled(session.execute.call_args.args[0])
    assert query.params[field + "_1"] == ("identity" if field == "user_id" else "user@example.com")
    assert query.params["delete_flag_1"] == "N"


def test_missing_account_lookup_returns_none(session):
    assert account.get_account("missing", session) is None


def test_ambiguous_accounts_are_rejected(session):
    session.execute.return_value.scalars.return_value.all.return_value = [object(), object()]
    with pytest.raises(AccountConflictError, match="Ambiguous"):
        account.get_account("ambiguous", session)


@pytest.mark.parametrize("invalid", ["", "   ", "mail@example.com", "line\nfeed", "a" * 101])
def test_invalid_username_never_takes_a_database_lock(session, invalid):
    with pytest.raises(InvalidUsernameError, match="USERNAME_INVALID"):
        account.update_account_username("mine", invalid, db_session=session)
    session.execute.assert_not_called()


def test_username_conflicts_block_creation_and_rename(session, mocker):
    mocker.patch.object(account, "get_account_by_username", return_value={"user_id": "other"})
    with pytest.raises(UsernameConflictError):
        account.create_account("me@example.com", username="Already Used", db_session=session)
    session.add.assert_not_called()
    session.reset_mock()
    with pytest.raises(UsernameConflictError):
        account.update_account_username("mine", "Already Used", db_session=session)
    assert all("pg_advisory" in str(call.args[0]) for call in session.execute.call_args_list)


def test_rename_accepts_own_casing_and_only_updates_username(session, mocker):
    lookup = mocker.patch.object(account, "get_account_by_username", return_value={"user_id": "mine"})
    assert account.update_account_username("mine", "  Name 用户 ", db_session=session) == "Name 用户"
    lookup.assert_called_once_with("Name 用户", session)
    statement = compiled(session.execute.call_args.args[0])
    assert statement.params["username"] == "Name 用户"
    assert statement.params["user_id_1"] == "mine"
    assert "password_hash" not in statement.params


@pytest.mark.parametrize("email", ["", "a" * 256, "invalid", "a@@example.com", "a @example.com"])
def test_invalid_email_never_writes_an_account(session, email):
    with pytest.raises(ValueError, match="Invalid account email"):
        account.create_account(email, db_session=session)
    session.add.assert_not_called()


@pytest.mark.parametrize("duplicate_by", ["get_account", "get_account_by_email"])
def test_duplicate_id_or_email_never_creates_account(session, mocker, duplicate_by):
    mocker.patch.object(account, duplicate_by, return_value={"user_id": "existing"})
    with pytest.raises(AccountConflictError, match="Email already exists"):
        account.create_account("user@example.com", user_id="identity", db_session=session)
    session.add.assert_not_called()


@pytest.mark.parametrize("password_enabled", [True, False])
def test_create_account_preserves_hash_or_disables_provider_only_password(session, password_enabled):
    encoded = hash_password("Password123") if password_enabled else None
    result = account.create_account(" User@Example.COM ", encoded, db_session=session)
    stored = session.add.call_args.args[0]
    assert str(UUID(result["user_id"])) == result["user_id"]
    assert stored.user_email == "user@example.com"
    assert stored.password_hash == encoded
    assert stored.password_login_enabled is password_enabled
    assert stored.password_hash_scheme == ("scrypt" if password_enabled else None)
    assert stored.token_version == 0
    assert "account_status" not in UserAccount.__table__.columns
    assert stored.delete_flag == "N"
    assert stored.email_confirmed_at is not None
    assert stored.created_by == stored.updated_by == result["user_id"]
    session.flush.assert_called_once()


def test_create_account_keeps_explicit_identity(session):
    assert account.create_account("user@example.com", user_id="original", db_session=session)["user_id"] == "original"


def test_explicit_api_only_account_has_no_email_or_password(session):
    result = account.create_account(None, user_id="api-user", api_only=True, created_by="admin", db_session=session)
    stored = session.add.call_args.args[0]
    assert result["user_id"] == "api-user"
    assert stored.user_email is stored.password_hash is stored.password_hash_scheme is stored.email_confirmed_at is None
    assert "account_status" not in UserAccount.__table__.columns and stored.password_login_enabled is False
    assert stored.source_metadata == {"api_only": True}
    assert stored.created_by == stored.updated_by == "admin"
    assert all("account-email:None" not in str(call) for call in session.execute.call_args_list)


@pytest.mark.parametrize("email,encoded", [("api@example.com", None), (None, "hash")])
def test_api_only_mode_cannot_smuggle_password_credentials(session, email, encoded):
    with pytest.raises(ValueError, match="API-only"):
        account.create_account(email, encoded, api_only=True, db_session=session)
    session.add.assert_not_called()


def test_normal_account_creation_still_requires_email(session):
    with pytest.raises(ValueError, match="Invalid account email"):
        account.create_account(None, db_session=session)
    session.add.assert_not_called()


def test_delete_account_disables_login_and_invalidates_existing_tokens(session):
    account.delete_account("identity", session)
    query = compiled(session.execute.call_args.args[0])
    assert query.params["delete_flag"] == "Y"
    assert "account_status" not in query.params
    assert query.params["password_hash"] is None
    assert query.params["password_login_enabled"] is False
    assert query.params["updated_by"] == "identity"
    assert "token_version=(nexent.user_account_t.token_version +" in str(query)
    assert query.params["delete_flag_1"] == "N"


@pytest.mark.parametrize("role", sorted(SPECIAL_ROLES))
def test_delete_account_refuses_special_identities_without_consulting_memberships(session, role):
    """A tenant cascade soft-deletes memberships first, so the guard must read the account row."""
    session.execute.return_value.scalars.return_value.all.return_value = [
        UserAccount(user_id="identity", user_email="root@example.com", user_roles=[role])
    ]
    with pytest.raises(ForbiddenError, match="Special identities"):
        account.delete_account("identity", session)
    assert session.execute.call_count == 1
    lookup = str(compiled(session.execute.call_args.args[0]))
    assert "user_account_t" in lookup
    assert "user_tenant_t" not in lookup


@pytest.mark.parametrize("role", ["ADMIN", "DEV", "USER", "OPS"])
def test_delete_account_still_disables_ordinary_identities(session, mocker, role):
    mocker.patch.object(account, "get_account", return_value={"user_id": "identity", "user_roles": [role]})
    account.delete_account("identity", session)
    query = compiled(session.execute.call_args.args[0])
    assert query.params["delete_flag"] == "Y"
    assert query.params["password_hash"] is None
    assert query.params["password_login_enabled"] is False


@pytest.mark.parametrize("rowcount,changed", [(1, True), (0, False)])
def test_password_update_compares_old_hash_and_increments_token_version(session, rowcount, changed):
    session.execute.return_value.rowcount = rowcount
    encoded = hash_password("NewPassword456")
    assert account.change_password("identity", "old-hash", encoded) is changed
    query = compiled(session.execute.call_args.args[0])
    assert query.params["password_hash_1"] == "old-hash"
    assert "account_status" not in str(query)
    assert query.params["delete_flag_1"] == "N"
    assert query.params["password_hash"] == encoded
    assert query.params["password_hash_scheme"] == "scrypt"
    assert query.params["password_login_enabled"] is True
    assert "token_version=(nexent.user_account_t.token_version +" in str(query)


@pytest.mark.parametrize("existing", [None, {"user_id": "identity"}])
def test_profile_email_change_normalizes_and_keeps_current_identity(session, mocker, existing):
    mocker.patch.object(account, "get_account", return_value={"user_id": "identity"})
    lookup = mocker.patch.object(account, "get_account_by_email", return_value=existing)
    account.set_account_profile("identity", "DEV", " Updated@Example.COM ", "actor", session)
    lookup.assert_called_once_with("updated@example.com", session)
    query = compiled(session.execute.call_args.args[0])
    assert query.params["user_email"] == "updated@example.com"
    assert query.params["user_roles"] == ["DEV"]
    assert "user_role" not in query.params
    assert query.params["updated_by"] == "actor"

def test_username_index_reads_canonical_keys_and_active_account_owners(session):
    assert account.username_keys(set(), session) == {}
    assert account.username_owners(set(), session) == {}
    session.execute.assert_not_called()

    session.execute.return_value.all.return_value = [("Alice", "alice"), ("用户", "用户")]
    assert account.username_keys({"用户", "Alice"}, session) == {"Alice": "alice", "用户": "用户"}
    assert session.execute.call_args.args[1] == {"names": ["Alice", "用户"]}

    session.execute.return_value.all.return_value = [("alice", "owner")]
    assert account.username_owners({"alice"}, session) == {"alice": "owner"}
    statement = compiled(session.execute.call_args.args[0])
    assert statement.params["delete_flag_1"] == "N"
    assert "lower(nexent.user_account_t.username)" in str(statement)


def test_rename_fails_when_account_is_no_longer_available(session, mocker):
    from contracts.errors.exceptions import UnauthorizedError

    mocker.patch.object(account, "get_account_by_username", return_value=None)
    session.execute.return_value.rowcount = 0
    with pytest.raises(UnauthorizedError, match="Account is unavailable"):
        account.update_account_username("missing", "Available Name", db_session=session)
    assert compiled(session.execute.call_args.args[0]).params["user_id_1"] == "missing"
