# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for management.api.identity.api_key endpoints."""
from http import HTTPStatus
from unittest.mock import patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from management.services.permission.api_keys import ApiKeyChange
from management.api.identity.api_key import router
from contracts.errors.exceptions import ForbiddenError, NotFoundException, UnauthorizedError, ValidationError


app = FastAPI()
app.include_router(router)
client = TestClient(app)


class TestApiKeyEndpoints:
    @patch("management.api.identity.api_key.list_tenant_api_keys")
    @patch("management.api.identity.api_key.get_current_user_context")
    def test_list_api_keys_passes_paging_and_requester_context(self, mock_context, mock_list):
        mock_context.return_value = ("admin-1", "tenant-1", "ADMIN")
        mock_list.return_value = {"items": [{"user_id": "user-1"}], "total": 1}

        response = client.get(
            "/api-keys?tenant_id=tenant-1&page=2&page_size=10&sort_order=asc",
            headers={"Authorization": "Bearer token"},
        )

        assert response.status_code == HTTPStatus.OK
        assert response.json()["data"]["total"] == 1
        mock_list.assert_called_once_with(
            actor_tenant_id="tenant-1",
            actor_role="ADMIN",
            tenant_id="tenant-1",
            page=2,
            page_size=10,
            sort_order="asc",
        )

    @patch("management.api.identity.api_key.refresh_user_api_key")
    @patch("management.api.identity.api_key.get_current_user_context")
    def test_refresh_api_key_uses_email_target(self, mock_context, mock_refresh):
        mock_context.return_value = ("admin-1", "tenant-1", "ADMIN")
        mock_refresh.return_value = ApiKeyChange("user-1", "api.user@example.com", 1, "nexent-new-key")

        response = client.post(
            "/api-keys/refresh",
            headers={"Authorization": "Bearer token"},
            json={"email": "api.user@example.com"},
        )

        assert response.status_code == HTTPStatus.OK
        assert response.json()["data"]["api_key"] == "nexent-new-key"
        mock_refresh.assert_called_once_with(
            actor_user_id="admin-1",
            actor_tenant_id="tenant-1",
            actor_role="ADMIN",
            user_id=None,
            email="api.user@example.com",
        )

    @patch("management.api.identity.api_key.revoke_user_api_keys")
    @patch("management.api.identity.api_key.get_current_user_context")
    def test_revoke_api_key_uses_user_id_target(self, mock_context, mock_revoke):
        mock_context.return_value = ("admin-1", "tenant-1", "ADMIN")
        mock_revoke.return_value = ApiKeyChange("user-1", None, 2, None)

        response = client.delete(
            "/api-keys?user_id=user-1",
            headers={"Authorization": "Bearer token"},
        )

        assert response.status_code == HTTPStatus.OK
        assert response.json()["data"] == {
            "user_id": "user-1", "email": None, "api_key": None, "revoked_count": 2,
        }
        mock_revoke.assert_called_once_with(
            actor_user_id="admin-1",
            actor_tenant_id="tenant-1",
            actor_role="ADMIN",
            user_id="user-1",
            email=None,
        )

    @patch("management.api.identity.api_key.list_tenant_api_keys", side_effect=UnauthorizedError("invalid token"))
    @patch("management.api.identity.api_key.get_current_user_context")
    def test_list_api_keys_maps_service_authorization_error(self, mock_context, _):
        mock_context.return_value = ("admin-1", "tenant-1", "ADMIN")

        response = client.get("/api-keys?tenant_id=tenant-1", headers={"Authorization": "Bearer token"})

        assert response.status_code == HTTPStatus.UNAUTHORIZED
        assert response.json()["detail"] == "invalid token"

    @patch("management.api.identity.api_key.refresh_user_api_key", side_effect=NotFoundException("user missing"))
    @patch("management.api.identity.api_key.get_current_user_context")
    def test_refresh_api_key_maps_missing_user_error(self, mock_context, _):
        mock_context.return_value = ("admin-1", "tenant-1", "ADMIN")

        response = client.post(
            "/api-keys/refresh",
            headers={"Authorization": "Bearer token"},
            json={"user_id": "user-1"},
        )

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert response.json()["detail"] == "user missing"

    def test_revoke_api_key_rejects_missing_or_duplicate_targets(self):
        missing_response = client.delete("/api-keys", headers={"Authorization": "Bearer token"})
        duplicate_response = client.delete(
            "/api-keys?user_id=user-1&email=api.user@example.com",
            headers={"Authorization": "Bearer token"},
        )

        assert missing_response.status_code == HTTPStatus.BAD_REQUEST
        assert duplicate_response.status_code == HTTPStatus.BAD_REQUEST


@pytest.mark.parametrize(
    ("exception", "expected_status"),
    [
        (UnauthorizedError("invalid token"), HTTPStatus.UNAUTHORIZED),
        (ForbiddenError("not allowed"), HTTPStatus.FORBIDDEN),
        (NotFoundException("missing"), HTTPStatus.NOT_FOUND),
        (ValidationError("invalid request"), HTTPStatus.BAD_REQUEST),
        (ValueError("invalid value"), HTTPStatus.BAD_REQUEST),
    ],
)
def test_map_error_maps_domain_exceptions_to_http_status(exception, expected_status):
    from management.api.identity.api_key import _map_error

    with pytest.raises(HTTPException) as raised:
        _map_error(exception)

    assert raised.value.status_code == expected_status


def test_map_error_reraises_unexpected_exception():
    from management.api.identity.api_key import _map_error

    unexpected = RuntimeError("database unavailable")
    with pytest.raises(RuntimeError, match="database unavailable"):
        _map_error(unexpected)
