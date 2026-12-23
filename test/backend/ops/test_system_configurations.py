# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""HTTP and authorization contracts for ops system configuration."""

import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from permission.authentication.session import authenticate
from contracts.system.settings_catalog import (
    DEFAULT_CATALOG,
    ConfigurationValidationError,
)
from ops.api.application import create_app
from permission.authorization.models import CurrentUser

from test.backend.configuration.test_catalog import EXPECTED_DEFAULTS


def _snapshot(**changes):
    return DEFAULT_CATALOG.build_snapshot({**EXPECTED_DEFAULTS, **changes})


def _items():
    return [
        {
            "key": item.key,
            "value": item.default,
            "default_value": item.default,
            "kind": item.kind,
            "group": item.group,
            "label_key": item.label_key,
            "description_key": item.description_key,
            "unit_key": item.unit_key,
            "effect_key": item.effect_key,
            "minimum": item.minimum,
            "maximum": item.maximum,
            "recommendation_available": False,
        }
        for item in DEFAULT_CATALOG.definitions
    ]


OPS_USER = CurrentUser("ops-user", "ops-tenant", "OPS", roles=("OPS",))


def _request(method, path, user=OPS_USER, **kwargs):
    app = create_app()
    if user is not None:
        app.dependency_overrides[authenticate] = lambda: user
    with TestClient(app) as client:
        return client.request(method, path, **kwargs)


def test_allowlist_read_authorizes_before_lookup_and_sanitizes_failures(mocker):
    endpoint = "/system_configurations/sandbox_network_allowlist"
    user = CurrentUser("admin", "tenant", "SU", roles=("SU",))
    allowed = mocker.patch("permission.operations.scope.has_permission", return_value=False)
    read = mocker.patch("ops.api.system.configuration.read_sandbox_allowlist", return_value={
        "desired_version": 4, "applied_version": None, "status": "pending", "rules": [],
    })
    assert _request("GET", endpoint, user).status_code == 403
    read.assert_not_called()
    allowed.return_value = True
    assert _request("GET", endpoint, OPS_USER).status_code == 403
    read.assert_not_called()
    response = _request("GET", endpoint, user)
    assert response.status_code == 200 and response.json() == read.return_value
    read.assert_called_once_with()
    read.side_effect = RuntimeError("private-backend-detail")
    response = _request("GET", endpoint, user)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "ALLOWLIST_UNAVAILABLE"
    assert "private-backend-detail" not in response.text


@pytest.mark.parametrize("conflict", [True, False])
def test_allowlist_save_does_not_expose_exception_text(mocker, conflict):
    from ops.services.system.configuration import SandboxAllowlistConflict

    user = CurrentUser("admin", "tenant", "SU", roles=("SU",))
    mocker.patch("permission.operations.scope.has_permission", return_value=True)
    error = SandboxAllowlistConflict if conflict else RuntimeError
    mocker.patch("ops.api.system.configuration.save_sandbox_allowlist", side_effect=error("private-backend-detail"))
    response = _request("PUT", "/system_configurations/sandbox_network_allowlist", user,
                        json={"expected_version": 0, "rules": []})
    assert response.status_code == (409 if conflict else 503)
    assert response.json()["detail"]["code"] == ("ALLOWLIST_VERSION_CONFLICT" if conflict else "ALLOWLIST_UNAVAILABLE")
    assert "private-backend-detail" not in response.text


def test_anonymous_request_is_rejected_before_configuration_lookup(mocker):
    lookup = mocker.patch(
        "ops.api.system.configuration.list_system_configurations",
        create=True,
    )

    response = _request("GET", "/system_configurations", None)

    assert response.status_code == 401
    lookup.assert_not_called()


def test_explicit_operations_permission_returns_exact_catalog(mocker):
    mocker.patch(
        "ops.api.system.configuration.authorize_operations",
        return_value="ops-user",
        create=True,
    )
    mocker.patch(
        "ops.api.system.configuration.list_system_configurations",
        return_value=_items(),
        create=True,
    )

    response = _request("GET",
        "/system_configurations", headers={"Authorization": "Bearer token"}
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 38
    assert len(payload["items"]) == 38
    assert {item["key"] for item in payload["items"]} == set(EXPECTED_DEFAULTS)
    assert all(item["recommendation_available"] is False for item in payload["items"])


def test_database_failure_is_a_safe_503(mocker):
    mocker.patch(
        "ops.api.system.configuration.authorize_operations",
        return_value="ops-user",
        create=True,
    )
    mocker.patch(
        "ops.api.system.configuration.list_system_configurations",
        side_effect=RuntimeError("postgres://user:secret@example.invalid"),
        create=True,
    )

    response = _request("GET",
        "/system_configurations", headers={"Authorization": "Bearer token"}
    )

    assert response.status_code == 503
    assert "secret" not in response.text
    assert "example.invalid" not in response.text


def test_patch_only_returns_saved_values_and_notification_degradation(mocker):
    authorize = mocker.patch(
        "ops.api.system.configuration.authorize_configuration_write",
        return_value="ops-user",
        create=True,
    )
    save = mocker.patch(
        "ops.api.system.configuration.save_system_configurations",
        return_value={
            "items": [_items()[0]],
            "notification": "degraded",
        },
        create=True,
    )

    response = _request("PATCH",
        "/system_configurations",
        headers={"Authorization": "Bearer token"},
        json={"changes": {"MAX_TENANT_COUNT": 5}},
    )

    assert response.status_code == 200
    assert response.json()["saved"] is True
    assert response.json()["notification"] == "degraded"
    assert "revision" not in response.text
    assert "consumer" not in response.text
    save.assert_called_once_with({"MAX_TENANT_COUNT": 5}, actor="ops-user")
    authorize.assert_called_once_with(OPS_USER)


def test_patch_permission_denied_uses_safe_error(mocker):
    from fastapi import HTTPException

    mocker.patch(
        "ops.api.system.configuration.authorize_configuration_write",
        side_effect=HTTPException(status_code=403, detail="private authorization state"),
    )

    response = _request("PATCH",
        "/system_configurations",
        json={"changes": {"MAX_TENANT_COUNT": 5}},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == {
        "code": "FORBIDDEN", "message": "Operations permission required",
    }


def test_patch_database_failure_is_a_safe_503(mocker):
    mocker.patch(
        "ops.api.system.configuration.authorize_configuration_write",
        return_value="ops-user",
    )
    mocker.patch(
        "ops.api.system.configuration.save_system_configurations",
        side_effect=RuntimeError("postgres://user:secret@example.invalid"),
    )

    response = _request("PATCH",
        "/system_configurations",
        json={"changes": {"MAX_TENANT_COUNT": 5}},
    )

    assert response.status_code == 503
    assert "secret" not in response.text
    assert "example.invalid" not in response.text


@pytest.mark.parametrize(
    "role,expected_status",
    [("SU", 200), ("OPS", 403), ("ADMIN", 403), ("USER", 403)],
)
def test_standard_operations_scope_controls_catalog_access(mocker, role, expected_status):
    user = CurrentUser("actor", "tenant", role, roles=(role,))
    mocker.patch(
        "permission.operations.scope.has_permission",
        side_effect=lambda roles, _permission: bool(set(roles) & {"OPS", "SU"}),
    )
    query = mocker.patch(
        "ops.api.system.configuration.list_system_configurations",
        return_value=_items(),
    )

    response = _request("GET", "/system_configurations", user)

    assert response.status_code == expected_status
    if expected_status == 200:
        query.assert_called_once_with()
    else:
        query.assert_not_called()


@pytest.mark.parametrize(
    "role,expected_status",
    [("SU", 200), ("OPS", 403), ("ADMIN", 403), ("USER", 403)],
)
def test_platform_configuration_write_requires_operations_role(
    mocker, role, expected_status
):
    user = CurrentUser("actor", "tenant", role, roles=(role,))
    mocker.patch("permission.operations.scope.has_permission", return_value=True)
    save = mocker.patch(
        "ops.api.system.configuration.save_system_configurations",
        return_value={"items": [_items()[0]], "notification": "published"},
    )

    response = _request("PATCH",
        "/system_configurations",
        user,
        json={"changes": {"MAX_TENANT_COUNT": 5}},
    )

    assert response.status_code == expected_status
    if expected_status == 200:
        save.assert_called_once_with({"MAX_TENANT_COUNT": 5}, actor="actor")
    else:
        save.assert_not_called()


@pytest.mark.parametrize("role", ["SU"])
def test_platform_configuration_write_requires_update_grant(mocker, role):
    user = CurrentUser("actor", "tenant", role, roles=(role,))
    mocker.patch("permission.operations.scope.has_permission", return_value=False)
    save = mocker.patch(
        "ops.api.system.configuration.save_system_configurations"
    )

    response = _request(
        "PATCH",
        "/system_configurations",
        user,
        json={"changes": {"MAX_TENANT_COUNT": 5}},
    )

    assert response.status_code == 403
    save.assert_not_called()


def test_invalid_business_batch_maps_to_400(mocker):
    mocker.patch(
        "ops.api.system.configuration.authorize_configuration_write",
        return_value="ops-user",
        create=True,
    )
    mocker.patch(
        "ops.api.system.configuration.save_system_configurations",
        side_effect=ConfigurationValidationError("internal validation details"),
        create=True,
    )

    response = _request("PATCH",
        "/system_configurations",
        headers={"Authorization": "Bearer token"},
        json={"changes": {"MAX_TENANT_COUNT": 0}},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == {
        "code": "INVALID_CONFIGURATION", "message": "Invalid system configuration",
    }


def test_malformed_request_maps_to_422(mocker):
    mocker.patch(
        "ops.api.system.configuration.authorize_configuration_write",
        return_value="ops-user",
        create=True,
    )

    response = _request("PATCH",
        "/system_configurations",
        headers={"Authorization": "Bearer token"},
        json={"changes": {}},
    )

    assert response.status_code == 422


@pytest.mark.parametrize(
    "key", [key for key in EXPECTED_DEFAULTS if key != "LLM_INCLUDE_LOGPROBS"]
)
def test_current_numeric_parameters_have_no_recommendation(mocker, key):
    mocker.patch(
        "ops.api.system.configuration.authorize_operations",
        return_value="ops-user",
        create=True,
    )

    response = _request("POST",
        "/system_configurations/recommendations",
        headers={"Authorization": "Bearer token"},
        json={"key": key},
    )

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "RECOMMENDATION_UNAVAILABLE"
    assert "value" not in response.json()["detail"]


def test_recommendation_permission_denied_uses_safe_error(mocker):
    from fastapi import HTTPException

    mocker.patch(
        "ops.api.system.configuration.authorize_operations",
        side_effect=HTTPException(status_code=403, detail="Operations permission required"),
    )

    response = _request("POST",
        "/system_configurations/recommendations",
        json={"key": "MAX_TENANT_COUNT"},
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "FORBIDDEN"


def test_unknown_recommendation_key_maps_to_400(mocker):
    mocker.patch(
        "ops.api.system.configuration.authorize_operations",
        return_value="ops-user",
    )

    response = _request("POST",
        "/system_configurations/recommendations",
        json={"key": "UNKNOWN_SETTING"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == {
        "code": "INVALID_CONFIGURATION_KEY", "message": "Unknown configuration key",
    }


def test_authorizer_requires_explicit_route_permission(mocker):
    from fastapi import HTTPException
    from ops.services.system.authorization import (
        authorize_operations,
    )

    user = CurrentUser("user", "tenant", "SU", roles=("SU",))
    scope = mocker.patch(
        "ops.services.system.authorization.operations_scope",
        side_effect=HTTPException(status_code=403, detail="Operations permission required"),
    )

    with pytest.raises(HTTPException):
        authorize_operations(user)
    scope.assert_called_once_with(user, None, "ops.configuration:read")


def test_authorizer_returns_user_for_operations_role(mocker):
    from ops.services.system.authorization import authorize_operations

    scope = mocker.patch(
        "ops.services.system.authorization.operations_scope",
        return_value=None,
    )
    user = CurrentUser("su-user", "ops-tenant", "SU", roles=("SU",))

    assert authorize_operations(user, "ops.configuration:update") == "su-user"
    scope.assert_called_once_with(user, None, "ops.configuration:update")


def test_authorizer_rejects_ops_before_scope_check(mocker):
    from fastapi import HTTPException
    from ops.services.system.authorization import authorize_operations

    scope = mocker.patch("ops.services.system.authorization.operations_scope")

    with pytest.raises(HTTPException, match="Super administrator role required"):
        authorize_operations(OPS_USER)
    scope.assert_not_called()


@pytest.mark.asyncio
async def test_configuration_io_uses_the_ops_control_lane(mocker):
    from ops.services.system.configuration import run_system_configuration_io

    manager = SimpleNamespace(run=AsyncMock(return_value={"saved": True}))
    operation = Mock()

    result = await run_system_configuration_io(
        manager, operation, {"MAX_TENANT_COUNT": 5}, actor="su-user"
    )

    assert result == {"saved": True}
    lane, spec, fn, changes = manager.run.await_args.args
    assert lane == "control-io"
    assert spec.task_name == "system-configuration-io"
    assert spec.owner == "ops.api.system_configurations"
    assert fn is operation
    assert changes == {"MAX_TENANT_COUNT": 5}
    assert manager.run.await_args.kwargs == {"actor": "su-user"}


def test_authorization_shares_the_control_io_thread_with_persistence(mocker):
    seen = {}

    def authorize(user):
        seen["authorization"] = threading.current_thread().name
        return "ops-user"

    def query():
        seen["persistence"] = threading.current_thread().name
        return _items()

    mocker.patch(
        "ops.api.system.configuration.authorize_operations", side_effect=authorize
    )
    mocker.patch(
        "ops.api.system.configuration.list_system_configurations", side_effect=query
    )

    response = _request("GET", "/system_configurations")

    assert response.status_code == 200
    assert seen["authorization"] == seen["persistence"]


def test_write_authorization_shares_the_control_io_thread_with_save(mocker):
    seen = {}

    def authorize(user):
        seen["authorization"] = threading.current_thread().name
        return "ops-user"

    def save(changes, *, actor):
        seen["persistence"] = threading.current_thread().name
        return {"items": [_items()[0]], "notification": "published"}

    mocker.patch(
        "ops.api.system.configuration.authorize_configuration_write",
        side_effect=authorize,
    )
    mocker.patch(
        "ops.api.system.configuration.save_system_configurations", side_effect=save
    )

    response = _request(
        "PATCH", "/system_configurations", json={"changes": {"MAX_TENANT_COUNT": 5}}
    )

    assert response.status_code == 200
    assert seen["authorization"] == seen["persistence"]


def test_paged_allowlist_contract_and_invalid_operations(mocker):
    path = "/system_configurations/sandbox_network_allowlist"
    user = CurrentUser("admin", "tenant", "SU", roles=("SU",))
    mocker.patch("permission.operations.scope.has_permission", return_value=True)
    read = mocker.patch("ops.api.system.configuration.read_sandbox_allowlist", return_value={"total": 8, "rules": []})
    assert _request("GET", path + "?page=2&page_size=10", user).status_code == 200
    read.assert_called_once_with(page=2, page_size=10)
    for query in ("page=0", "page_size=0", "page_size=101", "page=-1"):
        assert _request("GET", path + "?" + query, user).status_code == 422
    save = mocker.patch("ops.api.system.configuration.save_sandbox_allowlist", return_value={"total": 7})
    rule = {"type": "domain", "address": "host.example.com", "port": 443}
    for bad in ({"action": "add"}, {"action": "delete", "index": -1}, {"action": "delete"},
                {"action": "clear", "rule": rule}, {"action": "update", "rule": rule},
                {"action": "add", "index": 1, "rule": rule}, {"action": "clear", "rules": []}):
        assert _request("PUT", path, user, json={"expected_version": 7, **bad}).status_code == 422
    save.assert_not_called()
    payload = {"expected_version": 7, "action": "delete", "index": 5}
    assert _request("PUT", path, user, json=payload).json() == {"total": 7}
    assert save.call_args.args[0].index == 5
    from ops.services.system.configuration import SandboxAllowlistInvalid
    save.side_effect = SandboxAllowlistInvalid("ALLOWLIST_DUPLICATE")
    error = _request("PUT", path, user, json=payload)
    assert error.status_code == 422 and error.json()["detail"]["code"] == "ALLOWLIST_DUPLICATE"
