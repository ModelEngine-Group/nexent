# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Audit-only roles can review submissions but cannot take down others."""

import pytest

from contracts.errors.exceptions import ForbiddenError, UnauthorizedError
from management.services.repository.agent import publishing
from management.services.repository.mcp import service as mcp_service
from management.services.skill import repository as skill_repository


def _permissions(*points):
    allowed = set(points)

    def checker(_roles, permission):
        return permission in allowed

    return checker


def test_agent_audit_only_can_review_but_not_take_down(monkeypatch):
    monkeypatch.setattr(publishing, "has_permission", _permissions("agent_market:audit"))
    record = {
        "publisher_tenant_id": "tenant-a",
        "publisher_user_id": "publisher",
    }

    assert publishing._validate_repository_status_transition(
        user_role="R1",
        current_status="pending_review",
        new_status="shared",
        record=record,
        user_id="reviewer",
        tenant_id="tenant-a",
    ) is None
    assert publishing._validate_repository_status_transition(
        user_role="R1",
        current_status="pending_review",
        new_status="rejected",
        record=record,
        user_id="reviewer",
        tenant_id="tenant-a",
    ) is None
    with pytest.raises(UnauthorizedError):
        publishing._validate_repository_status_transition(
            user_role="R1",
            current_status="shared",
            new_status="not_shared",
            record=record,
            user_id="reviewer",
            tenant_id="tenant-a",
        )


def test_mcp_audit_only_can_review_but_not_take_down(monkeypatch):
    monkeypatch.setattr(mcp_service, "has_permission", _permissions("mcp_market:audit"))
    record = {"tenant_id": "tenant-a", "user_id": "publisher"}

    assert mcp_service._validate_market_status_transition(
        user_role="R1",
        current_status="pending_review",
        new_status="shared",
        record=record,
        user_id="reviewer",
        tenant_id="tenant-a",
    ) is None
    with pytest.raises(UnauthorizedError):
        mcp_service._validate_market_status_transition(
            user_role="R1",
            current_status="shared",
            new_status="not_shared",
            record=record,
            user_id="reviewer",
            tenant_id="tenant-a",
        )


def test_skill_audit_only_can_review_but_not_take_down(monkeypatch):
    monkeypatch.setattr(skill_repository, "has_permission", _permissions("skill_market:audit"))
    record = {
        "publisher_tenant_id": "tenant-a",
        "publisher_user_id": "publisher",
        "skill_info_json": {},
    }

    assert skill_repository._validate_repository_status_transition(
        user_role="R1",
        current_status="pending_review",
        new_status="shared",
        record=record,
        user_id="reviewer",
        tenant_id="tenant-a",
    ) is None
    with pytest.raises(ForbiddenError):
        skill_repository._validate_repository_status_transition(
            user_role="R1",
            current_status="shared",
            new_status="not_shared",
            record=record,
            user_id="reviewer",
            tenant_id="tenant-a",
        )
