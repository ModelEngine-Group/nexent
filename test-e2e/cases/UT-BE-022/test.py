# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""D1 backend policy tests for repository, sharing, runtime and memory."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest


STAGE = pytest.mark.stage("D1")




















@STAGE
@pytest.mark.case_id("UT-BE-022")
def test_monitoring_provider_and_status_normalization() -> None:
    # The time-range helper was retired with the /monitoring/models endpoint;
    # this case now proves provider and dashboard-role normalization only.
    from management.api.monitoring.monitoring import (
        _normalize_monitoring_dashboard_allowed_roles,
        _normalize_monitoring_provider,
    )

    assert _normalize_monitoring_provider(None) == "otlp"
    assert _normalize_monitoring_provider("  LANGFUSE ") == "langfuse"
    assert _normalize_monitoring_dashboard_allowed_roles(" su, ADMIN, su, , speed ") == ["SU", "ADMIN", "SPEED"]
    assert _normalize_monitoring_dashboard_allowed_roles(None) == []






