# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for tenant-scope resolution shared by permission boundaries."""

import pytest
from fastapi import HTTPException

from permissions.models import CurrentUser
from permissions.tenant_scope import resolve_personal_target_tenant, resolve_tenant_scope


def _user(role="ADMIN", tenant_id="tenant-a", roles=None):
    return CurrentUser(user_id="user-1", tenant_id=tenant_id, role=role, roles=roles)


class TestSuperUserScope:
    def test_defaults_to_the_super_user_tenant(self):
        assert resolve_tenant_scope(_user("SU")) == "tenant-a"

    def test_explicit_tenant_is_returned(self):
        assert resolve_tenant_scope(_user("SU"), "tenant-b") == "tenant-b"

    def test_allow_all_tenants_returns_no_tenant_filter(self):
        assert resolve_tenant_scope(_user("SU"), allow_all_tenants=True) is None

    def test_empty_super_user_tenant_still_allows_all_tenants(self):
        assert resolve_tenant_scope(_user("SU", tenant_id=""), allow_all_tenants=True) is None


class TestOrdinaryScope:
    def test_defaults_to_the_authenticated_tenant(self):
        assert resolve_tenant_scope(_user()) == "tenant-a"

    def test_matching_explicit_tenant_is_allowed(self):
        assert resolve_tenant_scope(_user(tenant_id="tenant-a"), "tenant-a") == "tenant-a"

    def test_foreign_tenant_is_rejected_with_the_default_detail(self):
        with pytest.raises(HTTPException) as error:
            resolve_tenant_scope(_user(), "tenant-b")

        assert error.value.status_code == 403
        assert error.value.detail == "Resource reads are limited to your tenant"

    def test_foreign_tenant_is_rejected_with_a_custom_detail(self):
        with pytest.raises(HTTPException) as error:
            resolve_tenant_scope(_user(), "tenant-b", denied_detail="Operations are limited to your tenant")

        assert error.value.detail == "Operations are limited to your tenant"

    def test_missing_authenticated_tenant_is_rejected(self):
        with pytest.raises(HTTPException) as error:
            resolve_tenant_scope(_user(tenant_id=""))

        assert error.value.status_code == 403

    @pytest.mark.parametrize("roles", [("DEV", "OPS"), ("ADMIN", "OPS"), ("USER", "DEV")])
    def test_multi_role_users_keep_the_tenant_boundary(self, roles):
        user = _user(roles[0], roles=roles)

        assert resolve_tenant_scope(user, "tenant-a") == "tenant-a"
        with pytest.raises(HTTPException):
            resolve_tenant_scope(user, "tenant-b")

    def test_retired_role_does_not_expand_scope(self):
        user = _user("SPEED")

        assert resolve_tenant_scope(user) == "tenant-a"
        with pytest.raises(HTTPException):
            resolve_tenant_scope(user, "tenant-b")


class TestPersonalTargetTenant:
    def test_explicit_matching_tenant_is_used(self):
        assert resolve_personal_target_tenant(_user(), "tenant-a") == "tenant-a"

    def test_missing_authenticated_tenant_cannot_target_personal_capacity(self):
        with pytest.raises(HTTPException) as error:
            resolve_personal_target_tenant(_user(tenant_id=""), None)

        assert error.value.status_code == 403
        assert error.value.detail == "Cannot access personal KB capacity for another tenant"

    def test_super_user_can_target_another_tenant(self):
        assert resolve_personal_target_tenant(_user("SU"), "tenant-b") == "tenant-b"

    def test_multi_role_admin_cannot_target_another_tenant(self):
        user = _user("ADMIN", roles=("ADMIN", "OPS"))

        with pytest.raises(HTTPException) as error:
            resolve_personal_target_tenant(user, "tenant-b")

        assert error.value.detail == "Cannot access personal KB capacity for another tenant"
