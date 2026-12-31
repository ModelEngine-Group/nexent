# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import types
import importlib.machinery
import json
import pytest
from unittest.mock import patch, MagicMock, AsyncMock
import unittest
import sys
import os

# Add path for correct imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../backend"))

# Mock external dependencies
boto3_module = types.ModuleType("boto3")
boto3_module.client = MagicMock()
boto3_module.resource = MagicMock()
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
sys.modules['boto3'] = boto3_module
# Apply critical patches before importing any modules
# This prevents real AWS/MinIO/Elasticsearch calls during import
patch('botocore.client.BaseClient._make_api_call', return_value={}).start()

# Patch storage factory and MinIO config validation to avoid errors during initialization
# These patches must be started before any imports that use MinioClient
storage_client_mock = MagicMock()
minio_mock = MagicMock()
minio_mock._ensure_bucket_exists = MagicMock()
minio_mock.client = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config', return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate', lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock).start()
patch('infrastructure.object_storage.client.minio_client', minio_mock).start()
patch('elasticsearch.Elasticsearch', return_value=MagicMock()).start()

# Import exception classes
from contracts.errors.exceptions import NoInviteCodeException, IncorrectInviteCodeException, InviteCodeExhaustedException, InviteCodeExpiredException, UserRegistrationException, UnauthorizedError, AppException, TenantResourceLimitError, ValidationError
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AccountConflictError

# Import the modules we need
from fastapi.testclient import TestClient
from http import HTTPStatus
from fastapi import FastAPI
from fastapi import HTTPException

# Create a test client with a fresh FastAPI app
from management.api.identity.user_management import router

app = FastAPI()
app.include_router(router)
client = TestClient(app)


class MockUser:
    """Mock User class for testing"""

    def __init__(self, user_id, email):
        self.id = user_id
        self.email = email


class TestServiceHealth:
    """Test service health endpoint"""

    @patch('management.api.identity.user_management.check_auth_service_health')
    def test_service_health_available(self, mock_health_check):
        """Test when auth service is available"""
        mock_health_check.return_value = True

        response = client.get("/user/service_health")

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["message"] == "Auth service is available"
        mock_health_check.assert_called_once()

    @patch('management.api.identity.user_management.check_auth_service_health')
    def test_service_health_unavailable(self, mock_health_check):
        """Test when auth service is unavailable"""
        mock_health_check.side_effect = ConnectionError("Connection failed")

        response = client.get("/user/service_health")

        assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
        data = response.json()
        assert data["detail"] == "Auth service is unavailable"
        mock_health_check.assert_called_once()

    @patch('management.api.identity.user_management.check_auth_service_health')
    def test_service_health_exception(self, mock_health_check):
        """Test when health check raises exception"""
        mock_health_check.side_effect = Exception("Connection error")

        response = client.get("/user/service_health")

        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        data = response.json()
        assert data["detail"] == "Auth service is unavailable"
        mock_health_check.assert_called_once()


class TestUserSignup:
    """Test user signup endpoint"""

    def test_signup_success_regular_user(self):
        """Test successful regular user registration"""
        with patch('management.api.identity.user_management.signup_user_with_invitation') as mock_signup:
            mock_signup.return_value = {"user_id": "123", "email": "test@example.com"}

            response = client.post(
                "/user/signup",
                json={
                    "email": "test@example.com",
                    "password": "password123",
                    "invite_code": "INVITE123"
                }
            )

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert "registered successfully" in data["message"]
            assert "data" in data
            mock_signup.assert_called_once_with(
                email="test@example.com",
                password="password123",
                invite_code="INVITE123",
                auto_login=True
            )

    def test_signup_success_regular_user_with_auto_login_false(self):
        """Test successful regular user registration with auto_login=false"""
        with patch('management.api.identity.user_management.signup_user_with_invitation') as mock_signup:
            mock_signup.return_value = {"user_id": "123", "email": "test@example.com"}

            response = client.post(
                "/user/signup",
                json={
                    "email": "test@example.com",
                    "password": "password123",
                    "invite_code": "INVITE123",
                    "auto_login": False
                }
            )

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert "registered successfully" in data["message"]
            assert "data" in data
            mock_signup.assert_called_once_with(
                email="test@example.com",
                password="password123",
                invite_code="INVITE123",
                auto_login=False
            )

    @pytest.mark.parametrize(
        "payload",
        [
            {"email": "test@example.com", "password": "password123"},
            {"email": "test@example.com", "password": "password123", "invite_code": None},
            {"email": "test@example.com", "password": "password123", "invite_code": ""},
            {"email": "test@example.com", "password": "password123", "invite_code": "   "},
        ],
    )
    def test_signup_requires_non_empty_invite_code(self, payload):
        with patch("management.api.identity.user_management.signup_user_with_invitation") as mock_signup:
            response = client.post("/user/signup", json=payload)

        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        mock_signup.assert_not_called()

    def test_signup_success_admin_user(self):
        """Test successful admin user registration"""
        with patch('management.api.identity.user_management.signup_user_with_invitation') as mock_signup:
            mock_signup.return_value = {"user_id": "123", "email": "admin@example.com"}

            response = client.post(
                "/user/signup",
                json={
                    "email": "admin@example.com",
                    "password": "password123",
                    "invite_code": "admin_code"
                }
            )

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert "🎉 User account registered successfully! Please start experiencing the AI assistant service." in data["message"]
            assert "data" in data
            mock_signup.assert_called_once_with(
                email="admin@example.com",
                password="password123",
                invite_code="admin_code",
                auto_login=True
            )

    def test_signup_success_admin_user_with_auto_login_false(self):
        """Test successful admin user registration with auto_login=false (tenant management scenario)"""
        with patch('management.api.identity.user_management.signup_user_with_invitation') as mock_signup:
            mock_signup.return_value = {"user_id": "123", "email": "admin@example.com"}

            response = client.post(
                "/user/signup",
                json={
                    "email": "admin@example.com",
                    "password": "password123",
                    "invite_code": "admin_code",
                    "auto_login": False
                }
            )

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert "registered successfully" in data["message"]
            mock_signup.assert_called_once_with(
                email="admin@example.com",
                password="password123",
                invite_code="admin_code",
                auto_login=False
            )

    def test_signup_no_invite_code_exception(self):
        """Test registration fails due to missing invite code"""
        with patch('management.api.identity.user_management.signup_user_with_invitation') as mock_signup:
            mock_signup.side_effect = NoInviteCodeException("No invite code configured")

            response = client.post(
                "/user/signup",
                json={
                    "email": "admin@example.com",
                    "password": "password123",
                    "invite_code": "INVITE123"
                }
            )

            assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
            data = response.json()
            assert data["detail"] == "INVITE_CODE_NOT_CONFIGURED"

    def test_signup_incorrect_invite_code_exception(self):
        """Test an invalid invite code returns 400 with the error-code contract"""
        with patch('management.api.identity.user_management.signup_user_with_invitation') as mock_signup:
            mock_signup.side_effect = IncorrectInviteCodeException("Invalid invite code")

            response = client.post(
                "/user/signup",
                json={
                    "email": "admin@example.com",
                    "password": "password123",
                    "invite_code": "wrong_code"
                }
            )

            assert response.status_code == HTTPStatus.BAD_REQUEST
            data = response.json()
            assert data["code"] == ErrorCode.TENANT_INVITE_CODE_INVALID.value
            assert data["message"]

    def test_signup_invite_code_exhausted_returns_400(self):
        """Regression: an exhausted invite code must not surface as 500/invalid"""
        with patch('management.api.identity.user_management.signup_user_with_invitation') as mock_signup:
            mock_signup.side_effect = InviteCodeExhaustedException()

            response = client.post(
                "/user/signup",
                json={
                    "email": "admin@example.com",
                    "password": "password123",
                    "invite_code": "EXHAUSTED"
                }
            )

            assert response.status_code == HTTPStatus.BAD_REQUEST
            data = response.json()
            assert data["code"] == ErrorCode.TENANT_INVITE_CODE_EXHAUSTED.value
            assert data["message"]

    def test_signup_invite_code_expired_returns_400(self):
        """Regression: an expired invite code must not surface as 500/invalid"""
        with patch('management.api.identity.user_management.signup_user_with_invitation') as mock_signup:
            mock_signup.side_effect = InviteCodeExpiredException()

            response = client.post(
                "/user/signup",
                json={
                    "email": "admin@example.com",
                    "password": "password123",
                    "invite_code": "EXPIRED"
                }
            )

            assert response.status_code == HTTPStatus.BAD_REQUEST
            data = response.json()
            assert data["code"] == ErrorCode.TENANT_INVITE_CODE_EXPIRED.value
            assert data["message"]

    def test_signup_validation_error_returns_400(self):
        """Test registration rejected by ASSET_OWNER feature flag returns 400."""
        with patch("management.api.identity.user_management.signup_user_with_invitation") as mock_signup:
            mock_signup.side_effect = ValidationError("ASSET_OWNER feature is not enabled")

            response = client.post(
                "/user/signup",
                json={
                    "email": "owner@example.com",
                    "password": "password123",
                    "invite_code": "AO123",
                },
            )

            assert response.status_code == HTTPStatus.BAD_REQUEST
            assert "ASSET_OWNER feature is not enabled" in response.json()["detail"]

    def test_signup_invitation_disabled_returns_403(self):
        """Test registration rejected by the invitation feature flag returns 403."""
        with patch("management.api.identity.user_management.signup_user_with_invitation") as mock_signup:
            mock_signup.side_effect = ValidationError("INVITATION_REGISTRATION_DISABLED")

            response = client.post(
                "/user/signup",
                json={
                    "email": "user@example.com",
                    "password": "password123",
                    "invite_code": "SHARE1",
                },
            )

            assert response.status_code == HTTPStatus.FORBIDDEN
            assert response.json()["detail"] == "INVITATION_REGISTRATION_DISABLED"

    def test_signup_tenant_limit_returns_standard_429_payload(self):
        """Test registration returns the structured tenant quota response."""
        with patch("management.api.identity.user_management.signup_user_with_invitation") as mock_signup:
            mock_signup.side_effect = TenantResourceLimitError(
                "Tenant user limit reached: maximum 10000 users per tenant",
                resource="users",
                scope="tenant",
                limit=10000,
                current_count=10000,
            )

            response = client.post(
                "/user/signup",
                json={
                    "email": "limit@example.com",
                    "password": "password123",
                    "invite_code": "LIMIT123",
                },
            )

        assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS
        assert response.json()["code"] == ErrorCode.TENANT_RESOURCE_EXCEEDED.value
        assert response.json()["details"]["limit"] == 10000

    def test_signup_registration_service_exception(self):
        """Test registration fails due to service error"""
        with patch('management.api.identity.user_management.signup_user_with_invitation') as mock_signup:
            mock_signup.side_effect = UserRegistrationException("Service error")

            response = client.post(
                "/user/signup",
                json={
                    "email": "test@example.com",
                    "password": "password123",
                    "invite_code": "INVITE123"
                }
            )

            assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
            data = response.json()
            assert data["detail"] == "REGISTRATION_SERVICE_ERROR"

    def test_signup_email_already_exists(self):
        """Test registration fails due to email already existing"""
        with patch('management.api.identity.user_management.signup_user_with_invitation') as mock_signup:
            mock_signup.side_effect = AccountConflictError("Email already exists")

            response = client.post(
                "/user/signup",
                json={
                    "email": "existing@example.com",
                    "password": "password123",
                    "invite_code": "INVITE123"
                }
            )

            assert response.status_code == HTTPStatus.CONFLICT
            data = response.json()
            assert data["detail"] == "EMAIL_ALREADY_EXISTS"

    def test_signup_weak_password(self):
        """Test registration fails due to weak password"""
        with patch('management.api.identity.user_management.signup_user_with_invitation') as mock_signup:
            mock_signup.side_effect = AppException(ErrorCode.PROFILE_PASSWORD_WEAK)

            response = client.post(
                "/user/signup",
                json={
                    "email": "test@example.com",
                    "password": "weakpass",
                    "invite_code": "INVITE123"
                }
            )

            assert response.status_code == HTTPStatus.BAD_REQUEST
            data = response.json()
            assert data["detail"] == "WEAK_PASSWORD"

    def test_signup_unknown_error(self):
        """Test registration fails due to unknown error"""
        with patch('management.api.identity.user_management.signup_user_with_invitation') as mock_signup:
            mock_signup.side_effect = Exception("Unknown error")

            response = client.post(
                "/user/signup",
                json={
                    "email": "test@example.com",
                    "password": "password123",
                    "invite_code": "INVITE123"
                }
            )

            assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
            data = response.json()
            assert data["detail"] == "UNKNOWN_ERROR"


class TestUserSignin:
    """Test user signin endpoint"""

    def test_signin_validation_error_returns_400(self):
        """Test login rejected by ASSET_OWNER feature flag returns 400."""
        with patch("management.api.identity.user_management.signin_user") as mock_signin:
            mock_signin.side_effect = ValidationError("ASSET_OWNER feature is not enabled")

            response = client.post(
                "/user/signin",
                json={
                    "email": "owner@example.com",
                    "password": "password123",
                },
            )

            assert response.status_code == HTTPStatus.BAD_REQUEST
            assert "ASSET_OWNER feature is not enabled" in response.json()["detail"]

    def test_signin_success(self):
        """Test successful user login"""
        with patch('management.api.identity.user_management.signin_user') as mock_signin:
            mock_signin.return_value = {
                "message": "Login successful",
                "data": {"access_token": "token123", "user_id": "123"}
            }

            response = client.post(
                "/user/signin",
                json={
                    "email": "test@example.com",
                    "password": "password123"
                }
            )

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Login successful"
            assert "access_token" in data["data"]
            mock_signin.assert_called_once_with(
                email="test@example.com",
                password="password123"
            )

    def test_signin_invalid_credentials(self):
        """Test login with invalid credentials"""
        with patch('management.api.identity.user_management.signin_user') as mock_signin:
            mock_signin.side_effect = UnauthorizedError("Invalid credentials")

            response = client.post(
                "/user/signin",
                json={
                    "email": "test@example.com",
                    "password": "wrong_password"
                }
            )

            assert response.status_code == HTTPStatus.UNAUTHORIZED
            data = response.json()
            assert data["detail"] == "Email or password error"

    def test_signin_unknown_error(self):
        """Test login with unknown error"""
        with patch('management.api.identity.user_management.signin_user') as mock_signin:
            mock_signin.side_effect = Exception("Database error")

            response = client.post(
                "/user/signin",
                json={
                    "email": "test@example.com",
                    "password": "password123"
                }
            )

            assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
            data = response.json()
            assert data["detail"] == "Login failed"


class TestRefreshToken:
    """Test refresh token endpoint"""

    def test_refresh_token_success(self):
        """Test successful token refresh"""
        with patch('management.api.identity.user_management.refresh_user_token') as mock_refresh:
            mock_refresh.return_value = {"access_token": "new_token", "refresh_token": "new_refresh"}

            response = client.post(
                "/user/refresh_token",
                json={"refresh_token": "old_refresh_token"},
                headers={"Authorization": "Bearer old_token"}
            )

            assert response.status_code == HTTPStatus.OK
            data = response.json()
            assert data["message"] == "Token refresh successful"
            assert "session" in data["data"]
            mock_refresh.assert_called_once_with("old_token", "old_refresh_token", None)

    def test_refresh_token_at_absolute_limit(self):
        with patch("management.api.identity.user_management.refresh_user_token", return_value=None):
            response = client.post(
                "/user/refresh_token",
                json={"refresh_token": "current_refresh_token"},
                headers={"Authorization": "Bearer current_token"},
            )

        assert response.status_code == HTTPStatus.NO_CONTENT
        assert response.content == b""

    def test_refresh_token_no_authorization(self):
        """Test token refresh without authorization header"""
        response = client.post(
            "/user/refresh_token",
            json={"refresh_token": "refresh_token"}
        )

        assert response.status_code == HTTPStatus.UNAUTHORIZED
        data = response.json()
        assert data["detail"] == "No authorization token provided"

    def test_refresh_token_no_refresh_token(self):
        """Test token refresh without refresh token in body"""
        response = client.post(
            "/user/refresh_token",
            json={},
            headers={"Authorization": "Bearer token"}
        )

        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        data = response.json()
        assert data["detail"] == "No refresh token provided"

    @pytest.mark.parametrize("body", [[], "invalid", None])
    def test_refresh_rejects_non_object_json(self, body):
        response = client.post(
            "/user/refresh_token",
            content=json.dumps(body),
            headers={"Authorization": "Bearer token", "Content-Type": "application/json"},
        )
        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        assert response.json() == {"detail": "No refresh token provided"}

    @pytest.mark.parametrize(("conflict", "status"), [(False, 401), (True, 409)])
    def test_refresh_maps_domain_rejections_and_forwards_request_id(self, conflict, status):
        from management.services.identity.local_session import RefreshConflict

        detail = "Session refresh was already processed" if conflict else "Invalid or expired access token"
        error = RefreshConflict(detail) if conflict else UnauthorizedError(detail)
        with patch("management.api.identity.user_management.refresh_user_token", side_effect=error) as refresh:
            response = client.post(
                "/user/refresh_token",
                json={"refresh_token": "fixture-refresh"},
                headers={"Authorization": "Bearer access", "X-Refresh-Request-Id": "fixture-request-id"},
            )
        assert response.status_code == status
        assert response.json() == {"detail": detail}
        refresh.assert_awaited_once_with("access", "fixture-refresh", "fixture-request-id")

    def test_refresh_rejects_malformed_request_identifier(self):
        response = client.post(
            "/user/refresh_token",
            headers={"Authorization": "Bearer token", "X-Refresh-Request-Id": "short"},
            json={"refresh_token": "a" * 32},
        )
        assert response.status_code == 422
        assert response.json()["detail"] == "Invalid refresh request identifier"

    def test_refresh_token_error(self):
        """Test token refresh with error"""
        with patch('management.api.identity.user_management.refresh_user_token') as mock_refresh:
            mock_refresh.side_effect = Exception("Refresh failed")

            response = client.post(
                "/user/refresh_token",
                json={"refresh_token": "refresh_token"},
                headers={"Authorization": "Bearer token"}
            )

            assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
            data = response.json()
            assert data["detail"] == "Refresh token failed"


class TestLogout:
    def test_logout_is_idempotent_without_auth(self):
        assert client.post("/user/logout").status_code == 200

    def test_invalid_jwt_cannot_revoke_arbitrary_cas_sid(self):
        with patch("management.api.identity.user_management.get_current_user_id", side_effect=UnauthorizedError("invalid")), patch("management.services.identity.local_session.revoke_cas_session_by_session_id") as revoke:
            assert client.post("/user/logout", headers={"Authorization":"Bearer forged"}).status_code == 200
            revoke.assert_not_called()

    def test_local_logout_revokes_only_the_authenticated_local_session(self):
        base = "management.api.identity.user_management"
        with (
            patch(f"{base}.get_current_user_id", return_value=("user", "tenant")),
            patch(f"{base}.extract_session_id_from_authorization", return_value="local:session"),
            patch("management.services.identity.local_session.revoke_local_session") as revoke_local,
            patch("management.services.identity.local_session.revoke_cas_session_by_session_id") as revoke_cas,
            patch(f"{base}.build_logout_url") as cas_url,
        ):
            response = client.post("/user/logout", headers={"Authorization": "Bearer valid"})

        assert response.status_code == HTTPStatus.OK
        assert response.json()["message"] == "Logout successful"
        revoke_local.assert_called_once_with("local:session", "user")
        revoke_cas.assert_not_called()
        cas_url.assert_not_called()

    def test_valid_cas_logout_revokes_session_and_returns_url(self):
        with patch("management.api.identity.user_management.get_current_user_id",return_value=("u","t")), patch("management.api.identity.user_management.extract_session_id_from_authorization",return_value="sid"), patch("management.api.identity.user_management.build_logout_url",return_value="https://cas.example.com/logout"), patch("management.services.identity.local_session.revoke_cas_session_by_session_id") as revoke:
            response=client.post("/user/logout",headers={"Authorization":"Bearer valid"})
            assert response.status_code==200
            assert response.json()["data"]["cas_logout_url"]=="https://cas.example.com/logout"
            revoke.assert_called_once_with("sid",actor="user")


class TestGetSession:
    """Test get session endpoint"""

    @patch('management.api.identity.user_management.get_session_by_authorization')
    def test_get_session_success(self, mock_get_session):
        """Test successful session retrieval"""
        mock_get_session.return_value = {
            "user_id": "123",
            "email": "test@example.com",
            "expires_at": "2024-01-01T00:00:00Z"
        }

        response = client.get(
            "/user/session",
            headers={"Authorization": "Bearer token"}
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["message"] == "Session is valid"
        assert "user_id" in data["data"]
        mock_get_session.assert_called_once_with("Bearer token")

    def test_get_session_no_authorization(self):
        """Test session retrieval without authorization header"""
        response = client.get("/user/session")

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["message"] == "User not logged in"
        assert data["data"] is None

    @patch('management.api.identity.user_management.get_session_by_authorization')
    def test_get_session_invalid(self, mock_get_session):
        """Test session retrieval with invalid session"""
        mock_get_session.side_effect = UnauthorizedError("Invalid session")

        response = client.get(
            "/user/session",
            headers={"Authorization": "Bearer invalid_token"}
        )

        assert response.status_code == HTTPStatus.UNAUTHORIZED
        data = response.json()
        assert data["detail"] == "User not logged in or session invalid"

    @patch('management.api.identity.user_management.get_session_by_authorization')
    def test_get_session_error(self, mock_get_session):
        """Test session retrieval with general error"""
        mock_get_session.side_effect = Exception("Database error")

        response = client.get(
            "/user/session",
            headers={"Authorization": "Bearer token"}
        )

        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        data = response.json()
        assert data["detail"] == "Get user session failed"


class TestGetCurrentUserId:
    """Test get current user ID endpoint"""

    @patch('management.api.identity.user_management.validate_token')
    def test_get_user_id_success_valid_token(self, mock_validate):
        """Test successful user ID retrieval with valid token"""
        mock_user = MockUser("user123", "test@example.com")
        mock_validate.return_value = (True, mock_user)

        response = client.get(
            "/user/current_user_id",
            headers={"Authorization": "Bearer token"}
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["message"] == "Get user ID successfully"
        assert data["data"]["user_id"] == "user123"
        mock_validate.assert_called_once_with("Bearer token")

    @patch('management.api.identity.user_management.validate_token')
    def test_get_user_id_token_validation_failed_returns_401(self, mock_validate):
        """Test that when token validation fails, return 401 (no fallback to parse token)"""
        mock_validate.return_value = (False, None)

        response = client.get(
            "/user/current_user_id",
            headers={"Authorization": "Bearer expired_token"}
        )

        assert response.status_code == HTTPStatus.UNAUTHORIZED
        data = response.json()
        assert "User not logged in or session invalid" in data["detail"]
        mock_validate.assert_called_once_with("Bearer expired_token")

    @patch('management.api.identity.user_management.validate_token')
    def test_get_user_id_invalid_session(self, mock_validate):
        """Test user ID retrieval with invalid session returns 401"""
        mock_validate.return_value = (False, None)

        response = client.get(
            "/user/current_user_id",
            headers={"Authorization": "Bearer invalid_token"}
        )

        assert response.status_code == HTTPStatus.UNAUTHORIZED
        data = response.json()
        assert "User not logged in or session invalid" in data["detail"]

    def test_get_user_id_no_authorization(self):
        """Test user ID retrieval without authorization header"""
        response = client.get("/user/current_user_id")

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["message"] == "User not logged in"
        assert data["data"]["user_id"] is None

    @patch('management.api.identity.user_management.validate_token')
    def test_get_user_id_error(self, mock_validate):
        """Test user ID retrieval with general error"""
        mock_validate.side_effect = Exception("Token validation error")

        response = client.get(
            "/user/current_user_id",
            headers={"Authorization": "Bearer token"}
        )

        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        data = response.json()
        assert data["detail"] == "Get user ID failed"


class TestCurrentUserInfo:
    """Test /current_user_info endpoint"""

    @patch('management.api.identity.user_management.validate_token')
    @patch('management.api.identity.user_management.get_user_info', new_callable=AsyncMock)
    def test_current_user_info_success(self, mock_get_user_info, mock_validate_token):
        """Test successful current user info retrieval"""
        # Setup mock user for token validation
        mock_user = MockUser("user123", "test@example.com")
        mock_validate_token.return_value = (True, mock_user)

        # Setup mock data with new format
        mock_user_info = {
            "user": {
                "user_id": "user123",
                "group_ids": [1, 2, 3],
                "tenant_id": "tenant456",
                "user_email": "test@example.com",
                "user_role": "USER",
                "permissions": ["agent:create", "agent:read"],
                "accessiblePages": ["chat", "agents"]
            }
        }
        mock_get_user_info.return_value = mock_user_info

        response = client.get(
            "/user/current_user_info",
            headers={"Authorization": "Bearer token"}
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["message"] == "Success"
        assert data["data"]["user"]["user_id"] == "user123"
        assert data["data"]["user"]["group_ids"] == [1, 2, 3]
        assert data["data"]["user"]["tenant_id"] == "tenant456"
        assert data["data"]["user"]["user_email"] == "test@example.com"
        assert data["data"]["user"]["user_role"] == "USER"
        assert data["data"]["user"]["auth_provider"] == "local"
        assert data["data"]["user"]["permissions"] == [
            "agent:create", "agent:read"]
        assert data["data"]["user"]["accessiblePages"] == ["chat", "agents"]
        mock_get_user_info.assert_called_once_with("user123")

    @patch('management.api.identity.user_management.extract_session_id_from_authorization')
    @patch('management.api.identity.user_management.get_provider_username')
    @patch('management.api.identity.user_management.validate_token')
    @patch('management.api.identity.user_management.get_user_info', new_callable=AsyncMock)
    def test_current_user_info_marks_cas_user(
        self,
        mock_get_user_info,
        mock_validate_token,
        mock_get_provider_username,
        mock_extract_session_id,
    ):
        """Test CAS-authenticated current user info includes auth provider"""
        mock_user = MockUser("user123", "test@example.com")
        mock_validate_token.return_value = (True, mock_user)
        mock_extract_session_id.return_value = "cas-session-123"
        mock_get_provider_username.return_value = "CAS User"
        mock_get_user_info.return_value = {
            "user": {
                "user_id": "user123",
                "group_ids": [1],
                "tenant_id": "tenant456",
                "user_email": "test@example.com",
                "user_role": "USER",
                "permissions": ["agent:read"],
                "accessiblePages": ["chat"]
            }
        }

        response = client.get(
            "/user/current_user_info",
            headers={"Authorization": "Bearer cas-token"}
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["data"]["user"]["auth_provider"] == "cas"
        assert data["data"]["user"]["username"] == "CAS User"
        mock_extract_session_id.assert_called_once_with("Bearer cas-token")
        mock_get_provider_username.assert_called_once_with("user123", "cas")

    @patch("management.api.identity.user_management.extract_session_id_from_authorization", return_value="local:123")
    @patch("management.api.identity.user_management.get_provider_username")
    @patch("management.api.identity.user_management.validate_token", return_value=(True, MockUser("user123", "test@example.com")))
    @patch("management.api.identity.user_management.get_user_info", new_callable=AsyncMock)
    def test_current_user_info_marks_local_session_as_local(
        self, mock_get_user_info, mock_validate_token, mock_get_provider_username, mock_extract_session_id,
    ):
        mock_get_user_info.return_value = {"user": {"user_id": "user123"}}

        response = client.get("/user/current_user_info", headers={"Authorization": "Bearer local-token"})

        assert response.status_code == HTTPStatus.OK
        assert response.json()["data"]["user"]["auth_provider"] == "local"
        mock_get_provider_username.assert_not_called()

    def test_current_user_info_no_authorization(self):
        """Test current user info retrieval without authorization header"""
        response = client.get("/user/current_user_info")

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["message"] == "User not logged in"
        assert data["data"] is None

    @patch('management.api.identity.user_management.validate_token')
    @patch('management.api.identity.user_management.get_user_info', new_callable=AsyncMock)
    def test_current_user_info_user_not_found(self, mock_get_user_info, mock_validate_token):
        """Test current user info when user is not found"""
        # Setup mock user for token validation
        mock_user = MockUser("user123", "test@example.com")
        mock_validate_token.return_value = (True, mock_user)

        mock_get_user_info.return_value = None

        response = client.get(
            "/user/current_user_info",
            headers={"Authorization": "Bearer token"}
        )

        assert response.status_code == HTTPStatus.UNAUTHORIZED
        data = response.json()
        assert "User not logged in or session invalid" in data["detail"]

    @patch('management.api.identity.user_management.validate_token')
    @patch('management.api.identity.user_management.get_user_info', new_callable=AsyncMock)
    def test_current_user_info_error(self, mock_get_user_info, mock_validate_token):
        """Test current user info with error"""
        # Setup mock user for token validation
        mock_user = MockUser("user123", "test@example.com")
        mock_validate_token.return_value = (True, mock_user)

        mock_get_user_info.side_effect = Exception("Database error")

        response = client.get(
            "/user/current_user_info",
            headers={"Authorization": "Bearer token"}
        )

        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        data = response.json()
        assert data["detail"] == "Get user information failed"


class TestRevokeUserAccount:
    @pytest.fixture(autouse=True)
    def authoritative_roles(self, mocker):
        self.role_context = mocker.patch("management.api.identity.user_management.get_current_user_context", return_value=("user", "tenant", ("USER",)))

    """Tests for the /user/revoke endpoint"""

    @patch('management.api.identity.user_management.delete_user_and_cleanup', new_callable=AsyncMock)
    @patch('management.api.identity.user_management.validate_token')
    @patch('management.api.identity.user_management.get_current_user_id')
    def test_revoke_success_regular_user(self, mock_get_ids, mock_validate, mock_revoke):
        mock_get_ids.return_value = ("user123", "tenant456")
        user = MagicMock()
        user.user_metadata = {"role": "user"}
        mock_validate.return_value = (True, user)

        response = client.post(
            "/user/revoke", headers={"Authorization": "Bearer token"})

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["message"] == "User account revoked"
        mock_revoke.assert_awaited_once_with(
            user_id="user123", tenant_id="tenant456")

    @patch('management.api.identity.user_management.validate_token')
    @patch('management.api.identity.user_management.get_current_user_id')
    def test_revoke_forbidden_admin(self, mock_get_ids, mock_validate):
        mock_get_ids.return_value = ("admin123", "tenant456")
        self.role_context.return_value = ("admin123", "tenant456", ("ADMIN",))
        user = MagicMock()
        user.user_metadata = {"role": "admin"}
        mock_validate.return_value = (True, user)

        response = client.post(
            "/user/revoke", headers={"Authorization": "Bearer token"})

        assert response.status_code == HTTPStatus.FORBIDDEN
        assert response.json()[
            "detail"] == "Admin account cannot be deleted via this endpoint"

    def test_revoke_no_authorization(self):
        response = client.post("/user/revoke")
        assert response.status_code == HTTPStatus.UNAUTHORIZED
        assert response.json()["detail"] == "No authorization token provided"

    @patch('management.api.identity.user_management.validate_token')
    @patch('management.api.identity.user_management.get_current_user_id')
    def test_revoke_invalid_session(self, mock_get_ids, mock_validate):
        mock_get_ids.return_value = ("user123", "tenant456")
        mock_validate.return_value = (False, None)

        response = client.post(
            "/user/revoke", headers={"Authorization": "Bearer invalid"})

        assert response.status_code == HTTPStatus.UNAUTHORIZED
        assert response.json()[
            "detail"] == "User not logged in or session invalid"

    @patch('management.api.identity.user_management.delete_user_and_cleanup', new_callable=AsyncMock)
    @patch('management.api.identity.user_management.validate_token')
    @patch('management.api.identity.user_management.get_current_user_id')
    def test_revoke_error(self, mock_get_ids, mock_validate, mock_revoke):
        mock_get_ids.return_value = ("user123", "tenant456")
        user = MagicMock()
        user.user_metadata = {"role": "user"}
        mock_validate.return_value = (True, user)
        mock_revoke.side_effect = Exception("boom")

        response = client.post(
            "/user/revoke", headers={"Authorization": "Bearer token"})

        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        assert response.json()["detail"] == "User revoke failed"


class TestIntegration:
    """Integration tests for user management flow"""

    @patch('management.api.identity.user_management.signup_user_with_invitation')
    @patch('management.api.identity.user_management.signin_user')
    @patch('management.api.identity.user_management.get_session_by_authorization')
    def test_complete_user_flow(self, mock_get_session, mock_signin, mock_signup):
        """Test complete user registration and authentication flow"""
        # 1. Register user
        mock_signup.return_value = {"user_id": "123", "email": "test@example.com"}
        signup_response = client.post(
            "/user/signup",
            json={
                "email": "test@example.com",
                "password": "password123",
                "invite_code": "INVITE123"
            }
        )
        assert signup_response.status_code == HTTPStatus.OK

        # 2. Sign in user
        mock_signin.return_value = {
            "message": "Login successful",
            "data": {"access_token": "token123", "user_id": "123"}
        }
        signin_response = client.post(
            "/user/signin",
            json={
                "email": "test@example.com",
                "password": "password123"
            }
        )
        assert signin_response.status_code == HTTPStatus.OK

        # 3. Get session
        mock_get_session.return_value = {
            "user_id": "123",
            "email": "test@example.com",
            "expires_at": "2024-01-01T00:00:00Z"
        }
        session_response = client.get(
            "/user/session",
            headers={"Authorization": "Bearer token123"}
        )
        assert session_response.status_code == HTTPStatus.OK

        # 4. Logout
        logout_response = client.post(
            "/user/logout",
            headers={"Authorization": "Bearer token123"}
        )
        assert logout_response.status_code == HTTPStatus.OK


class TestDataValidation:
    """Test data validation"""

    def test_signup_missing_fields(self):
        """Test signup with missing required fields"""
        response = client.post(
            "/user/signup",
            json={"email": "test@example.com"}  # Missing password
        )
        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY

    def test_signin_missing_fields(self):
        """Test signin with missing required fields"""
        response = client.post(
            "/user/signin",
            json={"email": "test@example.com"}  # Missing password
        )
        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY

    def test_signup_invalid_email_format(self):
        """Test signup with invalid email format"""
        response = client.post(
            "/user/signup",
            json={
                "email": "invalid-email",
                "password": "password123",
                "invite_code": None
            }
        )
        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


class TestCreateTokenEndpoint:
    """Tests for POST /tokens endpoint."""

    @patch('management.api.identity.user_management.create_token')
    @patch('management.api.identity.user_management.get_current_user_id')
    def test_create_token_success(self, mock_get_user_id, mock_create_token):
        """Test successful token creation."""
        mock_get_user_id.return_value = ("user-123", "tenant-456")
        mock_create_token.return_value = {
            "token_id": 1,
            "access_key": "nexent-abc123",
            "user_id": "user-123"
        }

        response = client.post(
            "/user/tokens",
            headers={"Authorization": "Bearer test-jwt-token"}
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["message"] == "success"
        assert data["data"]["token_id"] == 1

    @patch('management.api.identity.user_management.create_token')
    @patch('management.api.identity.user_management.get_current_user_id')
    def test_create_token_no_authorization(self, mock_get_user_id, mock_create_token):
        """Test token creation without authorization header."""
        response = client.post("/user/tokens")

        assert response.status_code == HTTPStatus.UNAUTHORIZED
        data = response.json()
        assert "No authorization header" in data["detail"]

    @patch('management.api.identity.user_management.get_current_user_id')
    def test_create_token_missing_user_id(self, mock_get_user_id):
        """Test token creation when user_id is missing from JWT."""
        mock_get_user_id.return_value = (None, None)

        response = client.post(
            "/user/tokens",
            headers={"Authorization": "Bearer test-jwt-token"}
        )

        assert response.status_code == HTTPStatus.UNAUTHORIZED
        data = response.json()
        assert "missing user_id" in data["detail"]

    @patch('management.api.identity.user_management.create_token')
    @patch('management.api.identity.user_management.get_current_user_id')
    def test_create_token_exception(self, mock_get_user_id, mock_create_token):
        """Test token creation with exception."""
        mock_get_user_id.return_value = ("user-123", "tenant-456")
        mock_create_token.side_effect = Exception("Database error")

        response = client.post(
            "/user/tokens",
            headers={"Authorization": "Bearer test-jwt-token"}
        )

        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR


class TestListTokensEndpoint:
    """Tests for GET /tokens endpoint."""

    @patch('management.api.identity.user_management.list_tokens_by_user')
    @patch('management.api.identity.user_management.get_current_user_context')
    def test_list_tokens_success(self, mock_get_user_context, mock_list_tokens):
        """Test successful token listing."""
        mock_get_user_context.return_value = ("user-123", "tenant-456", "USER")
        mock_list_tokens.return_value = [
            {"token_id": 1, "access_key": "nexent-key1", "user_id": "user-123"},
            {"token_id": 2, "access_key": "nexent-key2", "user_id": "user-123"}
        ]

        response = client.get(
            "/user/tokens?user_id=user-123",
            headers={"Authorization": "Bearer test-jwt-token"}
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["message"] == "success"
        assert len(data["data"]) == 2
        mock_list_tokens.assert_called_once_with("user-123", "USER")

    @patch('management.api.identity.user_management.get_current_user_id')
    def test_list_tokens_no_authorization(self, mock_get_user_id):
        """Test token listing without authorization header."""
        response = client.get("/user/tokens?user_id=user-123")

        assert response.status_code == HTTPStatus.UNAUTHORIZED
        data = response.json()
        assert "No authorization header" in data["detail"]

    @patch('management.api.identity.user_management.get_current_user_context')
    def test_list_tokens_forbidden_other_user(self, mock_get_user_context):
        """Test listing tokens for a different user is forbidden."""
        mock_get_user_context.return_value = ("user-123", "tenant-456", "USER")

        response = client.get(
            "/user/tokens?user_id=user-other",
            headers={"Authorization": "Bearer test-jwt-token"}
        )

        assert response.status_code == HTTPStatus.FORBIDDEN
        data = response.json()
        assert "cannot list tokens for other users" in data["detail"]

    @patch('management.api.identity.user_management.list_tokens_by_user')
    @patch('management.api.identity.user_management.get_current_user_context')
    def test_list_tokens_empty(self, mock_get_user_context, mock_list_tokens):
        """Test listing tokens when user has none."""
        mock_get_user_context.return_value = ("user-123", "tenant-456", "DEV")
        mock_list_tokens.return_value = []

        response = client.get(
            "/user/tokens?user_id=user-123",
            headers={"Authorization": "Bearer test-jwt-token"}
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["data"] == []

    @patch('management.api.identity.user_management.list_tokens_by_user')
    @patch('management.api.identity.user_management.get_current_user_context')
    def test_list_tokens_exception(self, mock_get_user_context, mock_list_tokens):
        """Test token listing with exception."""
        mock_get_user_context.return_value = ("user-123", "tenant-456", "USER")
        mock_list_tokens.side_effect = Exception("Database error")

        response = client.get(
            "/user/tokens?user_id=user-123",
            headers={"Authorization": "Bearer test-jwt-token"}
        )

        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR


class TestDeleteTokenEndpoint:
    """Tests for DELETE /tokens/{token_id} endpoint."""

    @patch('management.api.identity.user_management.delete_token')
    @patch('management.api.identity.user_management.get_current_user_id')
    def test_delete_token_success(self, mock_get_user_id, mock_delete_token):
        """Test successful token deletion."""
        mock_get_user_id.return_value = ("user-123", "tenant-456")
        mock_delete_token.return_value = True

        response = client.delete(
            "/user/tokens/1",
            headers={"Authorization": "Bearer test-jwt-token"}
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["message"] == "success"
        assert data["data"]["token_id"] == 1

    @patch('management.api.identity.user_management.get_current_user_id')
    def test_delete_token_no_authorization(self, mock_get_user_id):
        """Test token deletion without authorization header."""
        response = client.delete("/user/tokens/1")

        assert response.status_code == HTTPStatus.UNAUTHORIZED
        data = response.json()
        assert "No authorization header" in data["detail"]

    @patch('management.api.identity.user_management.delete_token')
    @patch('management.api.identity.user_management.get_current_user_id')
    def test_delete_token_not_found(self, mock_get_user_id, mock_delete_token):
        """Test deleting non-existent token."""
        mock_get_user_id.return_value = ("user-123", "tenant-456")
        mock_delete_token.return_value = False

        response = client.delete(
            "/user/tokens/999",
            headers={"Authorization": "Bearer test-jwt-token"}
        )

        assert response.status_code == HTTPStatus.NOT_FOUND
        data = response.json()
        assert "not found" in data["detail"]

    @patch('management.api.identity.user_management.delete_token')
    @patch('management.api.identity.user_management.get_current_user_id')
    def test_delete_token_exception(self, mock_get_user_id, mock_delete_token):
        """Test token deletion with exception."""
        mock_get_user_id.return_value = ("user-123", "tenant-456")
        mock_delete_token.side_effect = Exception("Database error")

        response = client.delete(
            "/user/tokens/1",
            headers={"Authorization": "Bearer test-jwt-token"}
        )

        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR


class TestUpdatePasswordEndpoint:
    """Tests for PUT /password endpoint."""

    @patch('management.api.identity.user_management.update_password', new_callable=AsyncMock)
    @patch('management.api.identity.user_management.get_current_user_id')
    def test_update_password_success(self, mock_get_user_id, mock_update_password):
        """Test successful password update returns the replacement session."""
        mock_get_user_id.return_value = ("user-123", "tenant-456")
        session = {
            "access_token": "fresh-access",
            "refresh_token": "fresh-refresh",
            "expires_at": 1760000000,
            "expires_in_seconds": 3600,
            "refresh_expires_at": 1760003600,
        }
        mock_update_password.return_value = session

        response = client.put(
            "/user/password",
            json={
                "old_password": "OldPass123",
                "new_password": "NewPass456"
            },
            headers={"Authorization": "Bearer test-jwt-token"}
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["message"] == "Password updated successfully"
        # The signin-style envelope lets the web proxy inject session cookies
        # so the current client stays signed in after the password change.
        assert data["data"] == {"session": session}
        mock_update_password.assert_awaited_once_with(
            user_id="user-123",
            old_password="OldPass123",
            new_password="NewPass456"
        )

    @patch('management.api.identity.user_management.update_password', new_callable=AsyncMock)
    @patch('management.api.identity.user_management.get_current_user_id')
    def test_update_password_invalid_old_password(self, mock_get_user_id, mock_update_password):
        """Test password update with incorrect old password."""
        mock_get_user_id.return_value = ("user-123", "tenant-456")
        mock_update_password.side_effect = UnauthorizedError("Invalid old password")

        with pytest.raises(AppException) as exc_info:
            client.put(
                "/user/password",
                json={
                    "old_password": "WrongPass123",
                    "new_password": "NewPass456"
                },
                headers={"Authorization": "Bearer test-jwt-token"}
            )

        assert exc_info.value.error_code == ErrorCode.PROFILE_INVALID_CREDENTIALS

    @patch('management.api.identity.user_management.update_password', new_callable=AsyncMock)
    @patch('management.api.identity.user_management.get_current_user_id')
    def test_update_password_weak_password(self, mock_get_user_id, mock_update_password):
        """Test password update with weak password."""
        mock_get_user_id.return_value = ("user-123", "tenant-456")
        mock_update_password.side_effect = AppException(ErrorCode.PROFILE_PASSWORD_WEAK)

        with pytest.raises(AppException) as exc_info:
            client.put(
                "/user/password",
                json={
                    "old_password": "OldPass123",
                    "new_password": "weak1234"
                },
                headers={"Authorization": "Bearer test-jwt-token"}
            )

        assert exc_info.value.error_code == ErrorCode.PROFILE_PASSWORD_WEAK

    @patch('management.api.identity.user_management.update_password', new_callable=AsyncMock)
    @patch('management.api.identity.user_management.get_current_user_id')
    def test_update_password_same_as_old(self, mock_get_user_id, mock_update_password):
        """Test password update with new password same as old."""
        mock_get_user_id.return_value = ("user-123", "tenant-456")
        mock_update_password.side_effect = AppException(ErrorCode.PROFILE_PASSWORD_SAME_AS_OLD)

        with pytest.raises(AppException) as exc_info:
            client.put(
                "/user/password",
                json={
                    "old_password": "SamePass123",
                    "new_password": "SamePass123"
                },
                headers={"Authorization": "Bearer test-jwt-token"}
            )

        assert exc_info.value.error_code == ErrorCode.PROFILE_PASSWORD_SAME_AS_OLD

    @patch('management.api.identity.user_management.update_password', new_callable=AsyncMock)
    @patch('management.api.identity.user_management.get_current_user_id')
    def test_update_password_unexpected_error(self, mock_get_user_id, mock_update_password):
        """Test password update with unexpected error."""
        mock_get_user_id.return_value = ("user-123", "tenant-456")
        mock_update_password.side_effect = Exception("Database error")

        response = client.put(
            "/user/password",
            json={
                "old_password": "OldPass123",
                "new_password": "NewPass456"
            },
            headers={"Authorization": "Bearer test-jwt-token"}
        )

        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR

    def test_update_password_missing_old_password(self):
        """Test password update with missing old_password field."""
        response = client.put(
            "/user/password",
            json={
                "new_password": "NewPass456"
            },
            headers={"Authorization": "Bearer test-jwt-token"}
        )

        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY

    def test_update_password_missing_new_password(self):
        """Test password update with missing new_password field."""
        response = client.put(
            "/user/password",
            json={
                "old_password": "OldPass123"
            },
            headers={"Authorization": "Bearer test-jwt-token"}
        )

        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


if __name__ == "__main__":
    pytest.main([__file__])
