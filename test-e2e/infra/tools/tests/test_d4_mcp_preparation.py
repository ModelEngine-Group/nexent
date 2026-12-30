# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify D4 cleanup using the real per-run registry and a controlled HTTP transport."""

from contextlib import asynccontextmanager
from pathlib import Path
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "automation"))
import prepare_d4_shared_assets as preparation
from shared import asset_cleanup, asset_registry


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["list", "missing", "wrong-id", "refresh", "scan", "retry", None])
async def test_d4_mcp_cleanup_survives_discovery_failure(tmp_path, monkeypatch, failure):
    monkeypatch.setenv("RESULT_DIR", str(tmp_path))
    monkeypatch.setenv("NEXENT_TEST_MCP_URL", "http://fixture/mcp")
    monkeypatch.setattr(preparation, "resolve_asset", lambda *a, **kw: None)
    identity = SimpleNamespace(id="owner", access_token="test")
    deleted = []
    service = {}

    def respond(request):
        path = request.url.path
        if request.method == "DELETE":
            deleted.append(path)
        elif path == "/mcp/add":
            service.update(name=json.loads(request.content)["name"], mcp_id=service.get("mcp_id", 41) + 1)
            return httpx.Response(200, json={"mcp_id": service["mcp_id"]})
        elif path == "/mcp/list":
            if failure == "list" or (failure == "retry" and service["mcp_id"] == 42):
                return httpx.Response(503)
            if failure == "wrong-id":
                service["mcp_id"] = 99
            return httpx.Response(200, json={"remote_mcp_server_list": [] if failure == "missing" else [service]})
        elif path == "/mcp/refresh-tools":
            assert request.url.params["mcp_id"] == str(service["mcp_id"])
            if failure == "refresh":
                return httpx.Response(503)
        elif path == "/tool/scan_tool":
            if failure == "scan":
                return httpx.Response(503)
        else:
            pytest.fail(path)
        return httpx.Response(200)

    @asynccontextmanager
    async def client(*args, **kwargs):
        async with httpx.AsyncClient(base_url="http://fixture", transport=httpx.MockTransport(respond)) as api:
            yield api

    monkeypatch.setattr(preparation, "client", client)
    monkeypatch.setattr(asset_cleanup, "client", client)
    monkeypatch.setattr(asset_cleanup, "sign_in", AsyncMock(return_value=identity))
    if failure:
        with pytest.raises(AssertionError):
            await preparation._ensure_controlled_mcp_service(identity)
        assert "service_name" not in asset_registry.all_registered_assets().get("mcp", {})
    if failure in (None, "retry"):
        result = await preparation._ensure_controlled_mcp_service(identity)
        assert result == (service["mcp_id"], service["name"])
    results = await asset_cleanup.cleanup_registered_assets()
    expected = ["/mcp/42", "/mcp/43"] if failure == "retry" else ["/mcp/42"]
    assert sorted(deleted) == expected
    assert [row["result"] for row in results] == ["DELETED"] * len(expected)
    assert await asset_cleanup.cleanup_registered_assets() == []
