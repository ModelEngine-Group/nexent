# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for Exception classes.

Tests the AppException class and helper functions.
"""
import pytest
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, TenantResourceLimitError, raise_error, tenant_resource_limit_error_payload


class TestAppException:
    """Test class for AppException."""

    def test_app_exception_to_dict(self):
        """Test AppException.to_dict() method."""
        exc = AppException(ErrorCode.DIFY_AUTH_ERROR, "Auth failed", {"key": "value"})
        result = exc.to_dict()

        assert result["code"] == "130204"
        assert result["message"] == "Auth failed"
        assert result["details"] == {"key": "value"}

    def test_app_exception_is_subclass_of_exception(self):
        """Test that AppException is a subclass of Exception."""
        assert issubclass(AppException, Exception)

class TestRaiseError:
    """Test class for raise_error helper function."""

    def test_raise_error_raises_app_exception(self):
        """Test that raise_error raises AppException."""
        with pytest.raises(AppException):
            raise_error(ErrorCode.DIFY_AUTH_ERROR)

class TestPersonalKbQuotaErrorCodes:
    """Test personal KB quota errors use the unified AppException contract."""

    def test_quota_exceeded_uses_forbidden_error_code(self):
        exc = AppException(
            ErrorCode.TENANT_PERSONAL_KB_QUOTA_EXCEEDED,
            "quota exceeded",
        )

        assert isinstance(exc, AppException)
        assert exc.error_code == ErrorCode.TENANT_PERSONAL_KB_QUOTA_EXCEEDED
        assert exc.http_status == 403
        assert exc.message == "quota exceeded"

class TestTenantResourceLimitError:
    """Test the structured tenant resource quota error contract."""

    def test_payload_uses_standard_error_code(self):
        exc = TenantResourceLimitError(
            "Tenant limit reached: maximum 100 tenants",
            resource="tenants",
            scope="platform",
            limit=100,
            current_count=100,
        )

        assert tenant_resource_limit_error_payload(exc) == {
            "code": "120104",
            "message": "Tenant limit reached: maximum 100 tenants",
            "details": {
                "resource": "tenants",
                "scope": "platform",
                "limit": 100,
                "current_count": 100,
            },
        }


class TestLegacyExceptions:
    """Test class for legacy exception classes."""

    def test_unauthorized_error_exists(self):
        """Test UnauthorizedError can be instantiated."""
        from contracts.errors.exceptions import UnauthorizedError
        exc = UnauthorizedError("Unauthorized")
        assert str(exc) == "Unauthorized"
