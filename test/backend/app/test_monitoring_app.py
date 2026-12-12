# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for the monitoring status API endpoint.

Verifies that:
- get_monitoring_status normalizes provider and dashboard role configuration
- the retired /monitoring/models route is no longer registered
"""

import sys
import os
import pytest
from fastapi.testclient import TestClient
from fastapi import FastAPI

PROJECT_ROOT = os.path.join(os.path.dirname(__file__), "../../..")
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

BACKEND_ROOT = os.path.join(PROJECT_ROOT, "backend")
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)


class TestMonitoringStatus:
    """Verify monitoring status endpoint used by the frontend top bar."""

    @pytest.mark.parametrize(
        ("configured_roles", "expected_roles"),
        [
            ("SU,SPEED", ["SU", "SPEED"]),
            (" su, ADMIN, su, , speed ", ["SU", "ADMIN", "SPEED"]),
            ("", []),
            (None, []),
        ],
    )
    def test_dashboard_allowed_roles_are_normalized(
        self, configured_roles, expected_roles
    ):
        from management.api.monitoring.monitoring import _normalize_monitoring_dashboard_allowed_roles

        assert (
            _normalize_monitoring_dashboard_allowed_roles(configured_roles)
            == expected_roles
        )

    def test_dashboard_url_comes_from_configuration(self, monkeypatch):
        from management.api.monitoring.monitoring import get_monitoring_status

        monkeypatch.setattr("management.api.monitoring.monitoring.ENABLE_TELEMETRY", True)
        monkeypatch.setattr("management.api.monitoring.monitoring.MONITORING_PROVIDER", "grafana")
        monkeypatch.setattr(
            "management.api.monitoring.monitoring.MONITORING_DASHBOARD_URL",
            "http://localhost:3002/d/nexent-llm-agent/nexent-agent-trace-monitoring?orgId=1",
        )
        monkeypatch.setattr(
            "management.api.monitoring.monitoring.MONITORING_DASHBOARD_ALLOWED_ROLES",
            "SU,ADMIN,SPEED",
        )

        status = get_monitoring_status()

        assert status["telemetry_enabled"] is True
        assert status["provider"] == "grafana"
        assert (
            status["dashboard_url"]
            == "http://localhost:3002/d/nexent-llm-agent/nexent-agent-trace-monitoring?orgId=1"
        )
        assert status["dashboard_allowed_roles"] == ["SU", "ADMIN", "SPEED"]
        assert status["dashboard_port"] is None
        assert status["dashboard_path"] is None

    def test_otlp_provider_status_has_no_ui(self, monkeypatch):
        from management.api.monitoring.monitoring import get_monitoring_status

        monkeypatch.setattr("management.api.monitoring.monitoring.ENABLE_TELEMETRY", True)
        monkeypatch.setattr("management.api.monitoring.monitoring.MONITORING_PROVIDER", "otlp")
        monkeypatch.setattr("management.api.monitoring.monitoring.MONITORING_DASHBOARD_URL", "")

        status = get_monitoring_status()

        assert status["telemetry_enabled"] is True
        assert status["dashboard_url"] is None
        assert status["dashboard_port"] is None
        assert status["dashboard_path"] is None

    def test_zipkin_provider_status_uses_configured_url(self, monkeypatch):
        from management.api.monitoring.monitoring import get_monitoring_status

        monkeypatch.setattr("management.api.monitoring.monitoring.ENABLE_TELEMETRY", True)
        monkeypatch.setattr("management.api.monitoring.monitoring.MONITORING_PROVIDER", "zipkin")
        monkeypatch.setattr(
            "management.api.monitoring.monitoring.MONITORING_DASHBOARD_URL",
            "http://localhost:9411",
        )

        status = get_monitoring_status()

        assert status["telemetry_enabled"] is True
        assert status["provider"] == "zipkin"
        assert status["dashboard_url"] == "http://localhost:9411"
        assert status["dashboard_port"] is None
        assert status["dashboard_path"] is None

    def test_langsmith_provider_status_has_no_local_ui(self, monkeypatch):
        from management.api.monitoring.monitoring import get_monitoring_status

        monkeypatch.setattr("management.api.monitoring.monitoring.ENABLE_TELEMETRY", True)
        monkeypatch.setattr("management.api.monitoring.monitoring.MONITORING_PROVIDER", "langsmith")
        monkeypatch.setattr("management.api.monitoring.monitoring.MONITORING_DASHBOARD_URL", "")

        status = get_monitoring_status()

        assert status["telemetry_enabled"] is True
        assert status["provider"] == "langsmith"
        assert status["dashboard_url"] is None
        assert status["dashboard_port"] is None
        assert status["dashboard_path"] is None

    def test_unsupported_provider_has_no_ui(self, monkeypatch):
        from management.api.monitoring.monitoring import get_monitoring_status

        monkeypatch.setattr("management.api.monitoring.monitoring.ENABLE_TELEMETRY", True)
        monkeypatch.setattr("management.api.monitoring.monitoring.MONITORING_PROVIDER", "unsupported")
        monkeypatch.setattr("management.api.monitoring.monitoring.MONITORING_DASHBOARD_URL", "")

        status = get_monitoring_status()

        assert status["provider"] == "unsupported"
        assert status["dashboard_url"] is None
        assert status["dashboard_port"] is None
        assert status["dashboard_path"] is None

    def test_status_endpoint_returns_success(self, monkeypatch):
        from management.api.monitoring.monitoring import router

        monkeypatch.setattr("management.api.monitoring.monitoring.ENABLE_TELEMETRY", True)
        monkeypatch.setattr("management.api.monitoring.monitoring.MONITORING_PROVIDER", "phoenix")
        monkeypatch.setattr(
            "management.api.monitoring.monitoring.MONITORING_DASHBOARD_URL",
            "http://localhost:6006",
        )
        monkeypatch.setattr(
            "management.api.monitoring.monitoring.MONITORING_DASHBOARD_ALLOWED_ROLES",
            "SU,ADMIN,SPEED",
        )

        app = FastAPI()
        app.include_router(router)
        client = TestClient(app)

        response = client.get("/monitoring/status")

        assert response.status_code == 200
        body = response.json()
        assert body["code"] == 0
        assert body["data"]["dashboard_url"] == "http://localhost:6006"
        assert body["data"]["dashboard_allowed_roles"] == [
            "SU",
            "ADMIN",
            "SPEED",
        ]

    def test_retired_models_route_is_not_registered(self):
        """Regression: the resource-management stats endpoint stays retired."""
        from management.api.monitoring.monitoring import router

        paths = {route.path for route in router.routes}
        assert "/monitoring/models" not in paths
        assert "/monitoring/status" in paths

    def test_retired_models_route_returns_404(self):
        """Regression: requests to the retired metrics endpoint get 404."""
        from management.api.monitoring.monitoring import router

        app = FastAPI()
        app.include_router(router)
        client = TestClient(app)

        response = client.get("/monitoring/models", params={"time_range": "24h"})
        assert response.status_code == 404