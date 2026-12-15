# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Unit tests for app_factory module.

Tests the create_app function and register_exception_handlers function
for FastAPI application factory with common configurations and exception handlers.
"""
import os
import sys
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

# Add the backend directory to path so we can import modules
backend_path = os.path.abspath(os.path.join(
    os.path.dirname(__file__), '../../../backend'))
sys.path.insert(0, backend_path)

# Import AppException from contracts.errors.exceptions where it is defined
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from contracts.constants import environment
from backend.http.server.app_factory import create_app, register_exception_handlers

class TestCreateApp:
    """Test class for create_app function."""

    def test_create_app_forwards_runtime_service_identity_matcher(self, monkeypatch):
        monkeypatch.setattr(environment, "GATEWAY_AUTH_ENABLED", True)
        monkeypatch.setattr(environment, "GATEWAY_SIGNING_SECRET", "runtime-auth-fixture-signing-key")
        monkeypatch.setattr(
            "gateway.identity.internal_tokens.verify_internal_runtime_jwt",
            lambda _authorization: ("fixture-user", "fixture-tenant"),
        )
        app = create_app(
            enable_monitoring=False,
            gateway_identity_audience="runtime",
            internal_runtime_request=lambda method, path: method == "POST" and path == "/service",
        )
        app.add_api_route("/service", lambda: {"ok": True}, methods=["POST"])
        app.add_api_route("/ordinary", lambda: {"ok": True}, methods=["POST"])
        client = TestClient(app)
        assert client.post("/service").json() == {"ok": True}
        assert client.post("/ordinary").status_code == 401

    @pytest.mark.asyncio
    async def test_create_app_forwards_runtime_service_identity_matcher(self, monkeypatch):
        monkeypatch.setattr(environment, "GATEWAY_AUTH_ENABLED", True)
        monkeypatch.setattr(environment, "GATEWAY_SIGNING_SECRET", "runtime-auth-fixture-signing-key")
        monkeypatch.setattr(
            "gateway.identity.internal_tokens.verify_internal_runtime_jwt",
            lambda _authorization: ("fixture-user", "fixture-tenant"),
        )
        app = create_app(
            enable_monitoring=False,
            gateway_identity_audience="runtime",
            internal_runtime_request=lambda method, path: method == "POST" and path == "/service",
        )

        async def ok():
            return {"ok": True}

        app.add_api_route("/service", ok, methods=["POST"])
        app.add_api_route("/ordinary", ok, methods=["POST"])
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://runtime") as client:
            assert (await client.post("/service")).json() == {"ok": True}
            assert (await client.post("/ordinary")).status_code == 401


class TestRegisterExceptionHandlers:
    """Test class for register_exception_handlers function."""

    def test_http_exception_handler(self):
        """Test HTTPException handler returns correct response."""
        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/test-http-exception")
        def raise_http_exception():
            raise HTTPException(status_code=404, detail="Not found")

        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/test-http-exception")

        assert response.status_code == 404
        assert response.json() == {"message": "Not found"}

    def test_app_exception_handler(self):
        """Test AppException handler returns correct response."""
        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/test-app-exception")
        def raise_app_exception():
            raise AppException(
                ErrorCode.COMMON_VALIDATION_ERROR, "Validation failed")

        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/test-app-exception")

        assert response.status_code == 400
        assert response.json()[
            "code"] == ErrorCode.COMMON_VALIDATION_ERROR.value
        assert response.json()["message"] == "Validation failed"

    def test_app_exception_handler_unauthorized(self):
        """Test AppException handler with UNAUTHORIZED error code."""
        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/test-unauthorized")
        def raise_unauthorized():
            raise AppException(ErrorCode.COMMON_UNAUTHORIZED,
                               "Unauthorized access")

        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/test-unauthorized")

        assert response.status_code == 401

    def test_app_exception_handler_forbidden(self):
        """Test AppException handler with FORBIDDEN error code."""
        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/test-forbidden")
        def raise_forbidden():
            raise AppException(ErrorCode.COMMON_FORBIDDEN, "Access forbidden")

        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/test-forbidden")

        assert response.status_code == 403

    def test_generic_exception_handler(self):
        """Test generic Exception handler returns correct response."""
        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/test-generic-exception")
        def raise_generic_exception():
            raise RuntimeError("Something went wrong")

        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/test-generic-exception")

        assert response.status_code == 500
        assert response.json() == {
            "message": "Internal server error, please try again later."}






class TestMonitoringImportFailure:
    """Test class for monitoring import failure scenarios.

    Tests the logger.warning when monitoring utilities are not available.
    """

    def test_create_app_monitoring_import_failure_logs_warning(self):
        """Test that create_app logs warning when monitoring module import fails."""
        import logging
        from unittest.mock import patch, MagicMock

        # Mock the monitoring module to raise ImportError
        with patch('backend.http.server.app_factory.monitoring_manager', None):
            with patch('backend.http.server.app_factory.logger') as mock_logger:
                # Create app with monitoring enabled - import will fail
                app = create_app(enable_monitoring=True)

                # Verify logger.warning was called with expected message
                mock_logger.warning.assert_called_once_with(
                    "Monitoring utilities not available"
                )

                assert app is not None
                assert isinstance(app, FastAPI)

    def test_create_app_monitoring_import_error_specific_exception(self):
        """Test that create_app handles ImportError specifically."""
        from unittest.mock import patch, MagicMock

        # Create a mock monitoring module that raises ImportError when accessed
        mock_module = MagicMock()
        mock_module.monitoring_manager = MagicMock()
        mock_module.monitoring_manager.setup_fastapi_app.side_effect = ImportError(
            "No module named 'monitoring'"
        )

        with patch('backend.http.server.app_factory.monitoring_manager', mock_module.monitoring_manager):
            with patch('backend.http.server.app_factory.logger') as mock_logger:
                app = create_app(enable_monitoring=True)

                # Should log warning about monitoring utilities not available
                mock_logger.warning.assert_called_with(
                    "Monitoring utilities not available"
                )

                assert app is not None



class TestQuotaExceededErrorHandler:
    """Test class for QuotaExceededError handler (lines 98-110)."""

    def test_quota_exceeded_error_returns_413(self):
        """Test QuotaExceededError returns 413 with correct body."""
        from contracts.errors.exceptions import QuotaExceededError

        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/test-quota")
        def raise_quota():
            raise QuotaExceededError(
                "Storage full",
                usage_bytes=1024,
                hard_limit_bytes=512,
                exceeded_by_bytes=512,
            )

        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/test-quota")

        assert response.status_code == 413
        body = response.json()
        assert body["error"] == "TenantStorageFull"
        assert body["message"] == "Storage full"
        assert body["usage_bytes"] == 1024
        assert body["hard_limit_bytes"] == 512
        assert body["exceeded_by_bytes"] == 512


class TestAidpExceptionHandlers:
    """Test class for AIDP permission subsystem exception handlers (lines 117-173)."""

    def test_aidp_kb_not_found_returns_404(self):
        """Test AidpKbNotFoundError returns 404 with kb_id."""
        from ext_components.aidp.consts.aidp_exceptions import AidpKbNotFoundError

        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/test-aidp-not-found")
        def raise_not_found():
            raise AidpKbNotFoundError(kb_id="kb-42", tenant_id="t-1")

        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/test-aidp-not-found")

        assert response.status_code == 404
        body = response.json()
        assert body["code"] == "AIDP_KB_NOT_FOUND"
        assert body["kb_id"] == "kb-42"
        assert "kb-42" in body["message"]

    def test_aidp_permission_denied_returns_403(self):
        """Test AidpKbPermissionDeniedError returns 403 with user/kb/required."""
        from ext_components.aidp.consts.aidp_exceptions import AidpKbPermissionDeniedError

        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/test-aidp-perm")
        def raise_perm():
            raise AidpKbPermissionDeniedError(
                kb_id="kb-7", user_id="user-1", required="write"
            )

        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/test-aidp-perm")

        assert response.status_code == 403
        body = response.json()
        assert body["code"] == "AIDP_PERMISSION_DENIED"
        assert body["kb_id"] == "kb-7"
        assert body["required"] == "write"

    def test_aidp_conflict_returns_409(self):
        """Test AidpKbConflictError returns 409 with kb_id."""
        from ext_components.aidp.consts.aidp_exceptions import AidpKbConflictError

        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/test-aidp-conflict")
        def raise_conflict():
            raise AidpKbConflictError(kb_id="kb-3", tenant_id="t-2")

        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/test-aidp-conflict")

        assert response.status_code == 409
        body = response.json()
        assert body["code"] == "AIDP_KB_CONFLICT"
        assert body["kb_id"] == "kb-3"

    def test_aidp_sync_error_returns_502(self):
        """Test AidpKbSyncError returns 502 with operation."""
        from ext_components.aidp.consts.aidp_exceptions import AidpKbSyncError

        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/test-aidp-sync")
        def raise_sync():
            raise AidpKbSyncError(operation="create", kb_id="kb-99")

        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/test-aidp-sync")

        assert response.status_code == 502
        body = response.json()
        assert body["code"] == "AIDP_SYNC_ERROR"
        assert body["operation"] == "create"

    def test_aidp_group_validation_returns_400(self):
        """Test AidpGroupValidationError returns 400 with invalid_ids."""
        from ext_components.aidp.consts.aidp_exceptions import AidpGroupValidationError

        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/test-aidp-group")
        def raise_group():
            raise AidpGroupValidationError(invalid_ids=[10, 20], tenant_id="t-5")

        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/test-aidp-group")

        assert response.status_code == 400
        body = response.json()
        assert body["code"] == "AIDP_GROUP_VALIDATION"
        assert body["invalid_ids"] == [10, 20]
        assert "t-5" in body["message"]


class TestAidpImportErrorBranch:
    """Optional provider availability is resolved when the shared module loads."""

    def test_register_skips_aidp_handlers_on_import_error(self):
        """Skip provider handlers when its module-level import is unavailable."""
        from unittest.mock import patch
        from ext_components.aidp.consts.aidp_exceptions import AidpKbNotFoundError

        with patch("backend.http.server.exception_handlers.AIDP_EXCEPTIONS_AVAILABLE", False):
            fresh_app = FastAPI()
            register_exception_handlers(fresh_app)

        assert AidpKbNotFoundError not in fresh_app.exception_handlers


class TestNexentCapabilityErrorInGenericHandler:
    """Test class for NexentCapabilityError path in generic handler (lines 184-192)."""

    def test_nexent_capability_error_returns_400(self):
        """Test NexentCapabilityError returns 400 via the generic handler."""
        from adapters.exception import NexentCapabilityError

        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/test-nexent-cap")
        def raise_cap():
            raise NexentCapabilityError("Feature X not supported in nexent mode")

        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/test-nexent-cap")

        assert response.status_code == 400
        body = response.json()
        assert "Feature X not supported" in body["message"]


class TestGenericHandlerAppExceptionDelegation:
    """Test class for the isinstance(exc, AppException) delegation in generic handler (line 182)."""

    def test_generic_handler_delegates_app_exception(self):
        """Test generic handler delegates AppException to app_exception_handler."""
        import asyncio

        app = FastAPI()
        register_exception_handlers(app)

        # Get a reference to the registered generic exception handler
        generic_handler = app.exception_handlers[Exception]

        # Create a request-like object and an AppException
        exc = AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Delegated error")

        response = asyncio.run(generic_handler(None, exc))

        assert response.status_code == 400
        body = __import__("json").loads(response.body)
        assert body["message"] == "Delegated error"
        assert body["code"] == ErrorCode.COMMON_VALIDATION_ERROR.value

    def test_token_expired_exception_handler(self):
        """Test TokenExpiredError handler returns 401 with TOKEN_EXPIRED code."""
        from contracts.errors.exceptions import TokenExpiredError

        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/test-token-expired")
        def raise_token_expired():
            raise TokenExpiredError("expired")

        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/test-token-expired")

        assert response.status_code == 401
        assert response.json() == {
            "message": "Session expired, please log in again",
            "code": "TOKEN_EXPIRED",
        }




class TestOpsMonitoringLifespanWiring:
    """The shared producer from infrastructure.monitoring wraps app lifespans."""

    @staticmethod
    def _stub_lifespan(state):
        @asynccontextmanager
        async def lifespan(_app):
            state["lifespan"] = True
            yield

        return lifespan

    @staticmethod
    def _stub_producer(state):
        @asynccontextmanager
        async def producer_lifespan():
            state["producer"] = True
            yield

        return producer_lifespan

    def test_enabled_combines_producer_and_lifespan(self, monkeypatch):
        import backend.http.server.app_factory as app_factory_module

        state = {}
        monkeypatch.setattr("contracts.constants.environment.OPS_MONITORING_ENABLED", True)
        monkeypatch.setattr(
            "infrastructure.monitoring.runtime.producer_lifespan", self._stub_producer(state))

        app = create_app(lifespan=self._stub_lifespan(state))
        with TestClient(app):
            pass

        assert state["producer"] is True
        assert state["lifespan"] is True
