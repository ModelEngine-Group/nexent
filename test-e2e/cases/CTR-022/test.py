# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the deployed handshake endpoint against controlled HTTP failures."""

import asyncio

import pytest
from aiohttp import web

from shared.http import assert_status, client
from shared.mock_network import mock_bind_host, mock_callback_url


@pytest.mark.stage("D2")
@pytest.mark.case_id("CTR-022")
@pytest.mark.asyncio
async def test_mcp_connection_maps_refused_upstream_without_server_error_leak(tenant_a_user) -> None:
    observed = []
    release = asyncio.Event()
    marker = "mcp-test-only"

    async def upstream(request):
        payload = await request.json()
        observed.append((request.path, payload.get("method"), request.headers.get("Authorization") == marker))
        if request.path == "/slow":
            await release.wait()
        if request.path == "/html":
            return web.Response(text="<html>Not MCP</html>", content_type="text/html")
        return web.Response(status=404 if request.path == "/missing" else 500)

    app = web.Application()
    app.router.add_post("/{path}", upstream)
    runner = web.AppRunner(app, shutdown_timeout=1)
    await runner.setup()
    try:
        site = web.TCPSite(runner, mock_bind_host(), 0)
        await site.start()
        base = mock_callback_url(runner.addresses[0][1])
        paths = [
            ("/missing", "MCP endpoint not found"),
            ("/missing", "MCP endpoint not found"),
            ("/slow", "MCP connection timeout"),
            ("/error", "MCP connection failed"),
            ("/html", "MCP protocol or endpoint invalid"),
        ]
        async with client("config", token=tenant_a_user.access_token, timeout=30) as api:
            response = await api.post("/mcp/test-connection", json={"server_url": "http://127.0.0.1:9/mcp"})
            assert_status(response, 200)
            assert response.json() in (
                {"success": False, "error": "MCP connection refused"},
                {"success": False, "error": "MCP address unreachable"},
            )
            for path, reason in paths:
                response = await api.post("/mcp/test-connection", json={
                    "server_url": base + path,
                    "authorization_token": marker,
                })
                assert_status(response, 200)
                assert response.json() == {"success": False, "error": reason}
        assert observed == [(path, "initialize", True) for path, _ in paths]
    finally:
        release.set()
        await runner.cleanup()
    assert not runner.addresses
