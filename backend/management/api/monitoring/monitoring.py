# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Model monitoring status API endpoint.

Reports telemetry state and the monitoring dashboard entrypoint for the
frontend. The legacy per-model metrics endpoint was retired together with
the resource-management statistics UI; the monitoring record write path
(SDK instrumentation and infrastructure adapters) is unaffected.
"""

from typing import Any

from fastapi import APIRouter

from contracts.constants.environment import ENABLE_TELEMETRY, MONITORING_DASHBOARD_ALLOWED_ROLES, MONITORING_DASHBOARD_URL, MONITORING_PROVIDER
from contracts.conversation.messages import ConversationResponse

router = APIRouter(prefix="/monitoring")


def _normalize_monitoring_provider(value: str | None) -> str:
    return str(value or "otlp").strip().lower()


def _normalize_monitoring_dashboard_allowed_roles(value: str | None) -> list[str]:
    """Normalize a comma-separated dashboard role allowlist."""
    roles: list[str] = []
    seen: set[str] = set()
    for item in str(value or "").split(","):
        role = item.strip().upper()
        if role and role not in seen:
            roles.append(role)
            seen.add(role)
    return roles


def get_monitoring_status() -> dict[str, Any]:
    """Return telemetry state and the monitoring UI entrypoint for frontend use."""
    telemetry_enabled = ENABLE_TELEMETRY
    provider = _normalize_monitoring_provider(MONITORING_PROVIDER)
    dashboard_url = MONITORING_DASHBOARD_URL.strip() or None

    return {
        "telemetry_enabled": telemetry_enabled,
        "provider": provider,
        "dashboard_url": dashboard_url,
        "dashboard_allowed_roles": _normalize_monitoring_dashboard_allowed_roles(MONITORING_DASHBOARD_ALLOWED_ROLES),
        "dashboard_port": None,
        "dashboard_path": None,
    }


@router.get("/status", response_model=ConversationResponse)
async def get_monitoring_status_endpoint():
    """Return whether monitoring UI should be shown in the frontend."""
    return ConversationResponse(
        code=0,
        message="success",
        data=get_monitoring_status(),
    )