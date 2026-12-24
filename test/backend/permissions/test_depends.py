# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Tests for FastAPI authentication and permission dependencies."""

import permission.authentication.session as depends_dependencies
import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
import permission.authorization.dependencies as depends


def test_personal_knowledge_capacity_is_retained_for_administrators():
    from permission.authorization.rbac import get_role_permissions

    from contracts.constants.constants import PERSONAL_KB_CAPACITY_PERMISSION

    assert PERSONAL_KB_CAPACITY_PERMISSION == "kb:full_scope"
    assert PERSONAL_KB_CAPACITY_PERMISSION in get_role_permissions("ADMIN")
    assert PERSONAL_KB_CAPACITY_PERMISSION not in get_role_permissions("USER")


def test_authenticate_uses_authorization_header(mocker, monkeypatch):
    mocker.patch(
        "permission.authentication.session.get_current_user_context",
        return_value=("user-1", "tenant-1", "USER"),
    )

    current_user = depends_dependencies.authenticate("Bearer token", None)

    assert current_user.user_id == "user-1"
    assert current_user.tenant_id == "tenant-1"
    assert current_user.normalized_role == "USER"


def test_authenticate_uses_bearer_credentials_when_header_is_missing(mocker, monkeypatch):
    get_context = mocker.patch(
        "permission.authentication.session.get_current_user_context",
        return_value=("user-1", "tenant-1", "DEV"),
    )
    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer", credentials="token"
    )

    current_user = depends_dependencies.authenticate(None, credentials)

    get_context.assert_called_once_with("token")
    assert current_user.normalized_role == "DEV"


def test_authenticate_rejects_missing_token_outside_speed_mode(monkeypatch):

    with pytest.raises(HTTPException) as raised:
        depends_dependencies.authenticate(None, None)

    assert raised.value.status_code == 401


def test_authenticate_does_not_restore_retired_anonymous_identity(mocker):
    get_context = mocker.patch("permission.authentication.session.get_current_user_context")
    with pytest.raises(HTTPException) as error:
        depends_dependencies.authenticate(None, None)
    assert error.value.status_code == 401
    get_context.assert_not_called()


def test_require_returns_user_when_permission_exists(mocker, monkeypatch):
    check = mocker.patch("permission.authorization.dependencies.has_permission", return_value=True)
    current_user = depends.CurrentUser("user-1", "tenant-1", "ADMIN")

    result = depends.require("kb.capacity:read")(current_user)

    assert result is current_user
    check.assert_called_once_with(current_user.effective_roles, "kb.capacity:read", tenant_id="tenant-1")


def test_require_rejects_missing_permission(mocker, monkeypatch):
    mocker.patch("permission.authorization.dependencies.has_permission", return_value=False)
    current_user = depends.CurrentUser("user-1", "tenant-1", "USER")

    with pytest.raises(HTTPException) as raised:
        depends.require("kb.capacity:manage")(current_user)

    assert raised.value.status_code == 403
    assert "kb.capacity:manage" in raised.value.detail


def test_retired_role_has_no_permission_bypass(mocker):
    check = mocker.patch("permission.authorization.dependencies.has_permission", return_value=False)
    with pytest.raises(HTTPException) as error:
        depends.require("kb.capacity:read")(depends.CurrentUser("retired", "tenant-1", "SPEED"))
    assert error.value.status_code == 403
    check.assert_called_once_with((), "kb.capacity:read", tenant_id="tenant-1")


def test_user_model_view_grant_does_not_authorize_model_writes():
    from nexent.authz import table

    table.reset()
    try:
        table.configure(lambda: [{
            "user_role": "USER",
            "permission_category": "RESOURCE",
            "permission_type": "MODEL",
            "permission_subtype": "VIEW",
            "tenant_id": "",
        }])
        table.refresh()
        current_user = depends.CurrentUser("user-1", "tenant-1", "USER")

        assert depends.require("model:view")(current_user) is current_user
        for operation in ("create", "edit", "delete"):
            with pytest.raises(HTTPException) as raised:
                depends.require(f"model:{operation}")(current_user)
            assert raised.value.status_code == 403
            assert raised.value.detail == f"Missing required permission: model:{operation}"
    finally:
        table.reset()


def test_require_access_returns_scope_and_groups(monkeypatch):
    from nexent.authz import Access, PermissionResult

    monkeypatch.setattr(
        depends,
        "resolve",
        lambda roles, permission, **kwargs: PermissionResult(access=Access.SCOPED),
    )
    monkeypatch.setattr(depends, "_operator_groups", lambda user: (3, 4))
    current_user = depends.CurrentUser("user-1", "tenant-1", "DEV", roles=("DEV",))

    result = depends.require_access("kb:view")(current_user)

    assert result.access is Access.SCOPED
    assert result.groups == (3, 4)


def test_require_access_denies_without_permission(monkeypatch):
    from nexent.authz import Access, PermissionResult

    monkeypatch.setattr(
        depends,
        "resolve",
        lambda roles, permission, **kwargs: PermissionResult(access=Access.NONE),
    )
    with pytest.raises(HTTPException) as raised:
        depends.require_access("kb:view")(depends.CurrentUser("user-1", "tenant-1", "USER"))

    assert raised.value.status_code == 403
