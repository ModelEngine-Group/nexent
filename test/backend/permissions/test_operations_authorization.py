# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for operations grants, tenant scope and authorization metadata."""

import pytest
from fastapi import HTTPException

from permission.authorization.models import CurrentUser
from permission.operations.scope import ACTIONS, authorization_metadata, operations_scope


def _user(role="OPS", tenant_id="tenant-a", roles=None):
    return CurrentUser("actor", tenant_id, role, roles=roles)


@pytest.fixture
def grants(mocker):
    granted = {"ops.dashboard:read"}

    def _has_permission(roles, permission):
        return permission in granted

    patched = mocker.patch("permission.operations.scope.has_permission", side_effect=_has_permission)
    return granted, patched


def test_permission_without_an_operations_role_is_rejected(grants):
    with pytest.raises(HTTPException) as error:
        operations_scope(_user("ADMIN"))

    assert error.value.status_code == 403
    assert error.value.detail == "Operations permission required"


def test_operations_role_without_the_permission_is_rejected(grants):
    with pytest.raises(HTTPException) as error:
        operations_scope(_user("OPS"), permission="ops.configuration:update")

    assert error.value.status_code == 403
    assert error.value.detail == "Operations permission required"


def test_operations_role_reads_its_own_tenant(grants):
    assert operations_scope(_user("OPS")) == "tenant-a"
    assert operations_scope(_user("OPS"), "tenant-a") == "tenant-a"


def test_operations_role_cannot_select_another_tenant(grants):
    with pytest.raises(HTTPException) as error:
        operations_scope(_user("OPS"), "tenant-b")

    assert error.value.detail == "Operations are limited to your tenant"


def test_operations_role_without_a_tenant_filter_stays_in_its_tenant(grants):
    assert operations_scope(_user("OPS"), None) == "tenant-a"


def test_super_user_scopes_operations_across_tenants(grants):
    user = _user("SU")

    assert operations_scope(user, "tenant-b") == "tenant-b"
    assert operations_scope(user) is None


def test_requested_permission_is_forwarded_verbatim(grants):
    granted, has_permission = grants
    granted.add("ops.configuration:update")

    operations_scope(_user("OPS"), permission="ops.configuration:update")

    has_permission.assert_called_once_with(("OPS",), "ops.configuration:update")


class TestAuthorizationMetadata:
    def test_super_user_metadata_reports_all_tenant_scope(self, grants):
        granted, _ = grants
        granted.update({"ops.dashboard:read", "ops.configuration:update"})

        metadata = authorization_metadata(_user("SU"))

        assert metadata["scope"] == "all_tenants"
        assert metadata["tenant_id"] == "tenant-a"
        assert metadata["permissions"] == {"dashboard": ["read"], "configuration": ["update"]}

    def test_operations_metadata_reports_current_tenant_scope(self, grants):
        granted, _ = grants
        granted.update({"ops.dashboard:read", "ops.dashboard:create", "ops.dashboard:update"})

        metadata = authorization_metadata(_user("OPS"))

        assert metadata["scope"] == "current_tenant"
        assert metadata["permissions"]["dashboard"] == ["read", "create", "update"]
        assert metadata["permissions"]["configuration"] == []

    def test_actions_are_reported_in_contract_order(self, grants):
        granted, _ = grants
        granted.update({f"ops.dashboard:{action}" for action in ACTIONS})

        metadata = authorization_metadata(_user("OPS"))

        assert metadata["permissions"]["dashboard"] == list(ACTIONS)

    def test_metadata_requires_the_dashboard_read_grant(self, grants):
        granted, _ = grants
        granted.clear()
        granted.add("ops.configuration:read")

        with pytest.raises(HTTPException) as error:
            authorization_metadata(_user("OPS"))

        assert error.value.status_code == 403
