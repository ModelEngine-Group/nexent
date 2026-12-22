# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for inventory-scope and resource-read tenant resolution."""

import pytest
from fastapi import HTTPException, Request

from contracts.errors.exceptions import TokenExpiredError, UnauthorizedError
from permission.authorization.models import CurrentUser
from permission.resources.access import INVENTORY_READ, require_inventory_scope, resource_read_tenant


def _user(role="OPS", tenant_id="tenant-a", roles=None):
    return CurrentUser("actor", tenant_id, role, roles=roles)


def _request(query=b"", authorization=b"Bearer token"):
    headers = [(b"authorization", authorization)] if authorization else []
    return Request({"type": "http", "headers": headers, "query_string": query})


@pytest.fixture
def inventory(mocker):
    state = {"granted": True, "lookups": []}

    def _has_permission(roles, permission):
        return state["granted"] and permission == INVENTORY_READ and bool({"OPS", "SU"} & set(roles))

    def _lookup(token):
        state["lookups"].append(token)
        return ("actor", "tenant-a", ("OPS",))

    mocker.patch("permission.resources.access.has_permission", side_effect=_has_permission)
    mocker.patch("permission.resources.access.get_current_user_context", side_effect=_lookup)
    return state


class TestRequireInventoryScope:
    def test_missing_inventory_grant_is_rejected(self, inventory):
        inventory["granted"] = False

        with pytest.raises(HTTPException) as error:
            require_inventory_scope(_user("OPS"))

        assert error.value.status_code == 403
        assert error.value.detail == "Operations permission required"

    def test_inventory_grant_without_a_tenant_filter_stays_in_the_own_tenant(self, inventory):
        assert require_inventory_scope(_user("OPS")) == "tenant-a"

    def test_super_user_inventory_scope_without_a_tenant_filter_returns_none(self, inventory):
        assert require_inventory_scope(_user("SU")) is None

    def test_inventory_grant_with_the_own_tenant_returns_the_tenant(self, inventory):
        assert require_inventory_scope(_user("OPS"), "tenant-a") == "tenant-a"

    def test_inventory_grant_cannot_target_another_tenant(self, inventory):
        with pytest.raises(HTTPException) as error:
            require_inventory_scope(_user("OPS"), "tenant-b")

        assert error.value.detail == "Operations are limited to your tenant"


class TestResourceReadTenant:
    def test_request_without_authorization_header_is_anonymous(self, inventory):
        assert resource_read_tenant(_request(authorization=None)) is None
        assert inventory["lookups"] == []

    def test_missing_request_and_user_is_anonymous(self, inventory):
        assert resource_read_tenant(None) is None
        assert inventory["lookups"] == []

    def test_invalid_token_is_treated_as_anonymous(self, inventory, mocker):
        mocker.patch(
            "permission.resources.access.get_current_user_context",
            side_effect=UnauthorizedError("invalid"),
        )

        assert resource_read_tenant(_request()) is None

    def test_expired_token_is_treated_as_anonymous(self, inventory, mocker):
        mocker.patch(
            "permission.resources.access.get_current_user_context",
            side_effect=TokenExpiredError("expired"),
        )

        assert resource_read_tenant(_request()) is None

    @pytest.mark.parametrize("role", ["ADMIN", "SU"])
    def test_management_roles_keep_default_resource_reads(self, inventory, role):
        assert resource_read_tenant(_request(), user=_user(role)) is None

    def test_user_without_inventory_grant_keeps_default_reads(self, inventory):
        inventory["granted"] = False

        assert resource_read_tenant(_request(), user=_user("OPS")) is None

    def test_single_role_operations_user_reads_its_own_tenant(self, inventory):
        assert resource_read_tenant(_request(), shared=True, user=_user("OPS")) == "tenant-a"

    def test_single_role_operations_user_without_request_reads_its_own_tenant(self, inventory):
        assert resource_read_tenant(None, shared=True, user=_user("OPS")) == "tenant-a"

    def test_multi_role_user_without_explicit_target_keeps_default_reads(self, inventory):
        user = _user("DEV", roles=("DEV", "OPS"))

        assert resource_read_tenant(_request(), shared=True, user=user) is None

    def test_multi_role_user_reads_its_own_tenant_when_not_shared(self, inventory):
        user = _user("DEV", roles=("DEV", "OPS"))

        assert resource_read_tenant(_request(), user=user) == "tenant-a"

    def test_blank_tenant_filters_are_ignored(self, inventory):
        request = _request(b"tenant_id=&tenant_id=tenant-a")

        assert resource_read_tenant(request, user=_user("OPS")) == "tenant-a"

    def test_foreign_tenant_target_is_rejected(self, inventory):
        request = _request(b"tenant_id=tenant-b")

        with pytest.raises(HTTPException) as error:
            resource_read_tenant(request, user=_user("OPS"))

        assert error.value.status_code == 403

    def test_any_foreign_target_in_a_multi_tenant_query_is_rejected(self, inventory):
        request = _request(b"tenant_id=tenant-a&tenant_id=tenant-b")

        with pytest.raises(HTTPException):
            resource_read_tenant(request, user=_user("OPS"))

    def test_token_roles_are_used_as_the_authoritative_role_array(self, inventory, mocker):
        lookup = mocker.patch(
            "permission.resources.access.get_current_user_context",
            return_value=("actor", "tenant-a", ("DEV", "OPS")),
        )

        # Not shared: the OPS grant in the array provides the inventory scope.
        assert resource_read_tenant(_request()) == "tenant-a"
        lookup.assert_called_once_with("Bearer token")

    def test_super_user_token_keeps_default_reads(self, inventory, mocker):
        mocker.patch(
            "permission.resources.access.get_current_user_context",
            return_value=("actor", "tenant-a", ("SU",)),
        )

        assert resource_read_tenant(_request(b"tenant_id=tenant-b")) is None
