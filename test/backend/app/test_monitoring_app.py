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
