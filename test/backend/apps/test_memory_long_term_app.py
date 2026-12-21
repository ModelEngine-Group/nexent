# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant long-term memory reads require the mem.tenant:view grant.

The user scope stays personal; the tenant scope is tenant data and must agree
with the role editor, which hides the tenant panel without the view point.
"""

from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture
def cli(monkeypatch):
    from management.api.memory import memory_long_term as app_module

    monkeypatch.setattr(
        app_module, "get_current_user_id", lambda auth: ("u1", "t1")
    )
    monkeypatch.setattr(
        app_module,
        "get_user_tenant_by_user_id",
        lambda user_id: {"user_role": "USER"},
    )
    service = MagicMock()
    service.get_active.return_value = None
    service.list_versions.return_value = []
    service.get_version.return_value = None
    monkeypatch.setattr(
        app_module, "get_memory_long_term_service", lambda: service
    )
    app = FastAPI()
    app.include_router(app_module.router)
    return TestClient(app), app_module, service


def test_tenant_read_requires_view(cli, monkeypatch):
    client, app_module, service = cli
    monkeypatch.setattr(app_module, "has_permission", lambda *a, **k: False)
    response = client.get(
        "/memory/long-term/tenant", headers={"Authorization": "Bearer test"}
    )
    assert response.status_code == 403
    service.get_active.assert_not_called()


def test_tenant_read_allowed_with_view(cli, monkeypatch):
    client, app_module, service = cli
    monkeypatch.setattr(app_module, "has_permission", lambda *a, **k: True)
    response = client.get(
        "/memory/long-term/tenant", headers={"Authorization": "Bearer test"}
    )
    assert response.status_code == 200
    service.get_active.assert_called_once()


def test_user_read_stays_personal(cli, monkeypatch):
    client, app_module, service = cli
    # Even without any grant the owner reads their own user-scope memory.
    monkeypatch.setattr(app_module, "has_permission", lambda *a, **k: False)
    response = client.get(
        "/memory/long-term/user", headers={"Authorization": "Bearer test"}
    )
    assert response.status_code == 200
    service.get_active.assert_called_once()