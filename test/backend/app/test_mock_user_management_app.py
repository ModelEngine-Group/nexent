# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import types

import pytest
from unittest.mock import patch, MagicMock, AsyncMock
import sys
import os

# Add path for correct imports
current_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(current_dir, "../../../backend"))

# Environment variables are now configured in conftest.py

boto3_mock = MagicMock()
minio_client_mock = MagicMock()
import importlib.machinery
boto3_module = types.ModuleType("boto3")
boto3_module.client = MagicMock()
boto3_module.resource = MagicMock()
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
sys.modules['boto3'] = boto3_module

# Patch storage factory and MinIO config validation to avoid errors during initialization
# These patches must be started before any imports that use MinioClient
storage_client_mock = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config', return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate', lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_client_mock).start()

from fastapi.testclient import TestClient
from http import HTTPStatus
from fastapi import FastAPI, HTTPException

# Create a test client with a fresh FastAPI app
from management.api.identity.mock_user_management import router

app = FastAPI()
app.include_router(router)
client = TestClient(app)


class TestServiceHealth:
    """Test service health endpoint with full coverage"""

    def test_service_health_success(self):
        """Test normal service health check"""
        response = client.get("/user/service_health")

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["message"] == "Auth service is available"

    @patch('management.api.identity.mock_user_management.JSONResponse', side_effect=Exception("Simulated error"))
    def test_service_health_exception_path(self, mock_json_response):
        """Test service health exception handling path"""
        response = client.get("/user/service_health")
        
        # When JSONResponse fails, FastAPI should return 500
        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        data = response.json()
        assert "Service health check failed" in data["detail"]


class TestUserSignup:
    """Test user signup endpoint with comprehensive coverage"""

    @patch('management.api.identity.mock_user_management.JSONResponse', side_effect=Exception("Test exception"))
    def test_signup_exception_handling(self, mock_json_response):
        """Test signup exception handling"""
        response = client.post(
            "/user/signup",
            json={
                "email": "error@example.com",
                "password": "password123",
                "invite_code": "MOCK_INVITE_CODE"
            }
        )
        
        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        data = response.json()
        assert "User registration failed" in data["detail"]


class TestUserSignin:
    """Test user signin endpoint"""

    @patch('management.api.identity.mock_user_management.JSONResponse', side_effect=Exception("Signin error"))
    def test_signin_exception_handling(self, mock_json_response):
        """Test signin exception handling"""
        response = client.post(
            "/user/signin",
            json={
                "email": "error@example.com",
                "password": "password123"
            }
        )
        
        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        data = response.json()
        assert "User login failed" in data["detail"]


class TestRefreshToken:
    """Test refresh token endpoint"""

    @patch('management.api.identity.mock_user_management.JSONResponse', side_effect=Exception("Time error"))
    def test_refresh_token_exception_handling(self, mock_json_response):
        """Test refresh token exception handling"""
        response = client.post(
            "/user/refresh_token",
            json={"refresh_token": "error_token"}
        )
        
        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        data = response.json()
        assert "Token refresh failed" in data["detail"]


class TestLogout:
    """Test logout endpoint"""

    @patch('management.api.identity.mock_user_management.JSONResponse', side_effect=Exception("Logout error"))
    def test_logout_exception_handling(self, mock_json_response):
        """Test logout exception handling"""
        response = client.post("/user/logout")
        
        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        data = response.json()
        assert "User logout failed" in data["detail"]


class TestGetSession:
    """Test get session endpoint"""

    @patch('management.api.identity.mock_user_management.JSONResponse', side_effect=Exception("Session error"))
    def test_get_session_exception_handling(self, mock_json_response):
        """Test session retrieval exception handling"""
        response = client.get("/user/session")
        
        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        data = response.json()
        assert "Session validation failed" in data["detail"]


class TestGetCurrentUserId:
    """Test get current user ID endpoint"""

    @patch('management.api.identity.mock_user_management.JSONResponse', side_effect=Exception("User ID error"))
    def test_get_user_id_exception_handling(self, mock_json_response):
        """Test user ID retrieval exception handling"""
        response = client.get("/user/current_user_id")
        
        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        data = response.json()
        assert "Failed to get user ID" in data["detail"]


class TestRequestValidation:
    """Test request validation for required fields"""

    def test_signup_missing_required_fields(self):
        """Test signup with missing required fields"""
        response = client.post(
            "/user/signup",
            json={"email": "test@example.com"}  # Missing password
        )
        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY

    def test_signin_missing_required_fields(self):
        """Test signin with missing required fields"""
        response = client.post(
            "/user/signin",
            json={"email": "test@example.com"}  # Missing password
        )
        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY

    @pytest.mark.parametrize("fields", [{}, {"email": "test@example.com", "username": "tester"}])
    def test_signin_rejects_missing_or_multiple_identifiers(self, fields):
        response = client.post("/user/signin", json={"password": "fixture", **fields})
        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        assert response.json() == {"detail": "Provide exactly one login identifier"}

class TestIntegrationFlow:
    """Test complete user flow integration"""

    def test_complete_user_flow(self):
        """Test complete user registration and authentication flow"""
        # 1. Register user
        signup_response = client.post(
            "/user/signup",
            json={
                "email": "flow@example.com",
                "password": "password123",
                "invite_code": "MOCK_INVITE_CODE"
            }
        )
        assert signup_response.status_code == HTTPStatus.OK
        token = signup_response.json()["data"]["session"]["access_token"]

        # 2. Sign in user
        signin_response = client.post(
            "/user/signin",
            json={
                "email": "flow@example.com",
                "password": "password123"
            }
        )
        assert signin_response.status_code == HTTPStatus.OK

        # 3. Get session
        session_response = client.get(
            "/user/session",
            headers={"Authorization": f"Bearer {token}"}
        )
        assert session_response.status_code == HTTPStatus.OK

        # 4. Get user ID
        user_id_response = client.get(
            "/user/current_user_id",
            headers={"Authorization": f"Bearer {token}"}
        )
        assert user_id_response.status_code == HTTPStatus.OK

        # 5. Refresh token
        refresh_response = client.post(
            "/user/refresh_token",
            json={"refresh_token": "mock_refresh_token"},
            headers={"Authorization": f"Bearer {token}"}
        )
        assert refresh_response.status_code == HTTPStatus.OK

        # 6. Logout
        logout_response = client.post(
            "/user/logout",
            headers={"Authorization": f"Bearer {token}"}
        )
        assert logout_response.status_code == HTTPStatus.OK



class TestGetCurrentUserInfo:
    """Test get current user info endpoint"""

    @patch('management.api.identity.mock_user_management.get_user_info', new_callable=AsyncMock)
    def test_get_user_info_success(self, mock_get_user_info):
        """Test successful user information retrieval"""
        # Setup mock to return valid user info
        mock_user_info = {
            "user": {
                "user_id": "user_id",
                "group_ids": [1, 2, 3],
                "tenant_id": "tenant_id",
                "user_email": "mock@example.com",
                "user_role": "admin",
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
        assert data["data"] == mock_user_info
        assert data["data"]["user"]["user_id"] == "user_id"
        assert data["data"]["user"]["group_ids"] == [1, 2, 3]
        assert data["data"]["user"]["tenant_id"] == "tenant_id"
        mock_get_user_info.assert_called_once_with("user_id")

    @patch('management.api.identity.mock_user_management.get_user_info', new_callable=AsyncMock)
    def test_get_user_info_not_found(self, mock_get_user_info):
        """Test user information not found (returns None)"""
        # Setup mock to return None (user not found)
        mock_get_user_info.return_value = None

        response = client.get(
            "/user/current_user_info",
            headers={"Authorization": "Bearer token"}
        )

        assert response.status_code == HTTPStatus.UNAUTHORIZED
        data = response.json()
        assert "User not logged in or session invalid" in data["detail"]
        mock_get_user_info.assert_called_once_with("user_id")

    @patch('management.api.identity.mock_user_management.get_user_info', new_callable=AsyncMock)
    def test_get_user_info_unauthorized_error(self, mock_get_user_info):
        """Test UnauthorizedError exception handling"""
        from contracts.errors.exceptions import UnauthorizedError
        
        # Setup mock to raise UnauthorizedError
        mock_get_user_info.side_effect = UnauthorizedError("User information not found")

        response = client.get(
            "/user/current_user_info",
            headers={"Authorization": "Bearer token"}
        )

        assert response.status_code == HTTPStatus.UNAUTHORIZED
        data = response.json()
        assert "User not logged in or session invalid" in data["detail"]
        mock_get_user_info.assert_called_once_with("user_id")

    @patch('management.api.identity.mock_user_management.get_user_info', new_callable=AsyncMock)
    def test_get_user_info_general_exception(self, mock_get_user_info):
        """Test general exception handling"""
        # Setup mock to raise a general exception
        mock_get_user_info.side_effect = Exception("Database connection error")

        response = client.get(
            "/user/current_user_info",
            headers={"Authorization": "Bearer token"}
        )

        assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        data = response.json()
        assert "Get user information failed" in data["detail"]
        mock_get_user_info.assert_called_once_with("user_id")

if __name__ == "__main__":
    pytest.main([__file__, "-v", "--cov=management.api.identity.mock_user_management", "--cov-report=term-missing"])
