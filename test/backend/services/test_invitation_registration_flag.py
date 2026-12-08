# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""ENABLE_INVITATION gates signup, invitation creation and OAuth completion."""

from contextlib import nullcontext
from unittest.mock import AsyncMock, MagicMock

import pytest

from contracts.constants.constants import (
    ADMIN_INVITE_CODE_TYPE,
    ASSET_OWNER_INVITE_CODE_TYPE,
    INVITATION_REGISTRATION_DISABLED_DETAIL,
)
from contracts.errors.exceptions import ValidationError
from management.services.permission.identity import authentication, invitations, oauth


@pytest.fixture
def invitation_flag_off(mocker):
    """Disable the invitation feature flag for the duration of a test."""
    return mocker.patch.object(invitations, "ENABLE_INVITATION", False)


@pytest.fixture
def invitation_flag_on(mocker):
    """Force the invitation feature flag on for the duration of a test."""
    return mocker.patch.object(invitations, "ENABLE_INVITATION", True)


class TestFlagHelpers:
    """is/require helpers expose the flag and raise the disabled detail."""

    def test_is_invitation_enabled_reflects_flag(self, invitation_flag_off):
        assert invitations.is_invitation_enabled() is False

    def test_require_invitation_enabled_raises_when_disabled(self, invitation_flag_off):
        with pytest.raises(ValidationError) as exc_info:
            invitations.require_invitation_enabled()
        assert str(exc_info.value) == INVITATION_REGISTRATION_DISABLED_DETAIL

    def test_require_invitation_enabled_passes_when_enabled(self, invitation_flag_on):
        invitations.require_invitation_enabled()


def _actor(role="SU"):
    return {"user_id": "actor", "tenant_id": "tenant-a", "user_roles": [role]}


def _mock_create_collaborators(mocker, invitation_id=42):
    """Mock everything create_invitation_code needs past the gate."""
    mocker.patch.object(invitations, "get_user_tenant_by_user_id", return_value=_actor())
    mocker.patch.object(invitations, "get_tenant_default_group_id", return_value=None)
    mocker.patch.object(invitations, "query_group_ids_by_user", return_value=[])
    mocker.patch.object(invitations, "query_invitation_by_code", return_value=None)
    session = MagicMock()
    mocker.patch.object(
        invitations, "get_db_session", side_effect=lambda: nullcontext(session)
    )
    mocker.patch.object(invitations, "lock_tenants")
    mocker.patch.object(invitations, "locked_members", return_value={"actor": _actor()})
    mocker.patch.object(
        invitations, "add_invitation", return_value=invitation_id
    )


class TestCreateInvitationGate:
    """Invitation creation is rejected unless the flag is on or the type is ADMIN_INVITE."""

    def test_disabled_rejects_user_invite(self, invitation_flag_off, mocker):
        _mock_create_collaborators(mocker)

        with pytest.raises(ValidationError) as exc_info:
            invitations.create_invitation_code(
                tenant_id="tenant-a",
                roles=("USER",),
                capacity=1,
                user_id="actor",
            )
        assert str(exc_info.value) == INVITATION_REGISTRATION_DISABLED_DETAIL
        invitations.add_invitation.assert_not_called()

    def test_disabled_rejects_asset_owner_invite(self, invitation_flag_off, mocker):
        _mock_create_collaborators(mocker)
        mocker.patch.object(
            invitations, "require_asset_owner_enabled", lambda: None
        )

        with pytest.raises(ValidationError) as exc_info:
            invitations.create_invitation_code(
                tenant_id="tenant-a",
                code_type=ASSET_OWNER_INVITE_CODE_TYPE,
                capacity=1,
                user_id="actor",
            )
        assert str(exc_info.value) == INVITATION_REGISTRATION_DISABLED_DETAIL

    def test_disabled_allows_admin_invite_tenant_bootstrap(self, invitation_flag_off, mocker):
        _mock_create_collaborators(mocker)

        result = invitations.create_invitation_code(
            tenant_id="tenant-a",
            code_type=ADMIN_INVITE_CODE_TYPE,
            capacity=1,
            user_id="actor",
        )

        assert result["code_type"] == ADMIN_INVITE_CODE_TYPE
        assert result["invitation_id"] == 42

    def test_enabled_allows_user_invite(self, invitation_flag_on, mocker):
        _mock_create_collaborators(mocker)

        result = invitations.create_invitation_code(
            tenant_id="tenant-a",
            roles=("USER",),
            capacity=1,
            user_id="actor",
        )

        assert result["code_type"] == "USER_INVITE"


def _mock_signup_collaborators(mocker, code_type):
    """Mock everything signup_user_with_invitation needs past the gate."""
    invitation = {
        "invitation_id": 42,
        "tenant_id": "tenant-a",
        "code_type": code_type,
        "roles": ["ADMIN"] if code_type == ADMIN_INVITE_CODE_TYPE else ["USER"],
    }
    mocker.patch.object(authentication, "get_invitation_by_code", return_value=invitation)
    mocker.patch.object(authentication, "validate_password_strength", return_value=True)
    mocker.patch.object(
        authentication,
        "register_invited_account",
        side_effect=lambda email, password_hash, code: (
            {"user_id": "new-user", "email": email},
            {"tenant_id": "tenant-a", "user_roles": ["USER"]},
        ),
    )
    mocker.patch.object(
        authentication, "init_tool_list_for_tenant", new=AsyncMock()
    )
    mocker.patch.object(
        authentication, "init_skill_list_for_tenant", new=AsyncMock()
    )
    mocker.patch.object(authentication, "build_token_response", return_value={})
    mocker.patch.object(
        authentication, "roles_from_record", return_value=("USER",)
    )


class TestSignupGate:
    """Signup with an invitation is rejected unless the flag is on or the invite is ADMIN_INVITE."""

    async def test_disabled_rejects_user_invite(
        self, invitation_flag_off, mocker
    ):
        _mock_signup_collaborators(mocker, "USER_INVITE")

        with pytest.raises(ValidationError) as exc_info:
            await authentication.signup_user_with_invitation(
                email="user@example.com",
                password="Str0ngPass",
                invite_code="SHARE1",
            )
        assert str(exc_info.value) == INVITATION_REGISTRATION_DISABLED_DETAIL
        authentication.register_invited_account.assert_not_called()

    async def test_disabled_allows_admin_invite_tenant_bootstrap(
        self, invitation_flag_off, mocker
    ):
        _mock_signup_collaborators(mocker, ADMIN_INVITE_CODE_TYPE)

        result = await authentication.signup_user_with_invitation(
            email="admin@example.com",
            password="Str0ngPass",
            invite_code="ADMIN1",
            auto_login=False,
        )

        assert result["user"]["email"] == "admin@example.com"
        assert result["session"] is None
        authentication.register_invited_account.assert_called_once()

    async def test_enabled_allows_user_invite(self, invitation_flag_on, mocker):
        _mock_signup_collaborators(mocker, "USER_INVITE")

        result = await authentication.signup_user_with_invitation(
            email="user@example.com",
            password="Str0ngPass",
            invite_code="SHARE1",
        )

        assert result["user"]["email"] == "user@example.com"


class TestOAuthCompleteGate:
    """OAuth completion is rejected outright while the flag is off."""

    async def test_disabled_rejects_before_any_lookup(
        self, invitation_flag_off, mocker
    ):
        get_account = mocker.patch.object(
            oauth, "get_oauth_account_by_provider", return_value=None
        )
        pending = {
            "provider": "github",
            "provider_user_id": "gh-1",
            "provider_email": "",
            "provider_username": "gh-user",
        }

        with pytest.raises(oauth.OAuthLinkError) as exc_info:
            await oauth.complete_pending_oauth_account(
                pending_identity=pending,
                password="Str0ngPass",
                invite_code="SHARE1",
            )
        assert str(exc_info.value) == INVITATION_REGISTRATION_DISABLED_DETAIL
        get_account.assert_not_called()
