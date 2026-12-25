# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Northbound model responses omit credentials without changing stored values."""

from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from test.backend.services.test_northbound_service import MockNorthboundContext, ns


@pytest.mark.asyncio
@pytest.mark.parametrize("credentials", [
    {"api_key": "synthetic-model-secret", "http_headers": {"Authorization": "synthetic-header-secret"}},
    {"api_key": "", "http_headers": {}},
    {"api_key": None, "http_headers": None},
    {},
])
async def test_northbound_models_omit_credentials(monkeypatch, credentials):
    models = [{"model_id": 7, "display_name": "Main model", "temperature": 0,
               "enabled": False, "extra": [{"api_key": "synthetic-nested-secret", "keep": None}],
               **credentials}]
    before = deepcopy(models)
    lookup = AsyncMock(return_value=models)
    monkeypatch.setattr(ns, "list_models_for_tenant", lookup)

    ctx = MockNorthboundContext()
    monkeypatch.setattr(ns, "get_user_role_by_tenant", lambda **kwargs: ("USER",))
    response = await ns.list_configured_models(ctx)

    assert response == {"message": "success", "requestId": "req-123", "data": [
        {"model_id": 7, "display_name": "Main model", "temperature": 0,
         "enabled": False, "extra": [{"keep": None}]},
    ]}
    lookup.assert_awaited_once_with(
        ctx.tenant_id, user=ns.CurrentUser(ctx.user_id, ctx.tenant_id, "", roles=("USER",))
    )
    assert models == before


@pytest.mark.asyncio
async def test_northbound_models_empty(monkeypatch):
    monkeypatch.setattr(ns, "list_models_for_tenant", AsyncMock(return_value=[]))
    assert await ns.list_configured_models(MockNorthboundContext()) == {
        "message": "success", "requestId": "req-123", "data": [],
    }


@pytest.mark.asyncio
async def test_northbound_models_lookup_error(monkeypatch):
    monkeypatch.setattr(ns, "list_models_for_tenant", AsyncMock(side_effect=RuntimeError("lookup failed")))
    with pytest.raises(RuntimeError, match="lookup failed"):
        await ns.list_configured_models(MockNorthboundContext())
