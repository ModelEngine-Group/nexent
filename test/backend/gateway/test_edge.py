# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Independent edge transport regressions (UT-BE-MGWI-001 through 004)."""

from unittest.mock import patch

import httpx
import pytest

from gateway.application import create_gateway_app
from gateway.proxy.routing import select_upstream, filtered_headers


@pytest.mark.asyncio
async def test_gateway_upstream_pool_limits_and_lifetime():
    app = create_gateway_app(authentication=False)
    with patch("gateway.application.httpx.AsyncClient", wraps=httpx.AsyncClient) as create_client:
        async with app.router.lifespan_context(app):
            client = app.state.client
            limits = create_client.call_args.kwargs["limits"]
            assert limits.max_connections == 200
            assert limits.max_keepalive_connections == 20
            assert client.timeout == httpx.Timeout(connect=10, read=None, write=30, pool=10)
    assert client.is_closed


@pytest.mark.asyncio
async def test_chat_retry_identity_headers_are_readable_across_origins():
    async def upstream(request):
        return httpx.Response(200, stream=httpx.ByteStream(b"data: answer\n\n"), headers={
            "X-User-Message-Id": "60", "X-User-Message-Index": "8",
        })

    app = create_gateway_app(authentication=False, transport=httpx.MockTransport(upstream))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://edge") as client:
            response = await client.post("/api/agent/run", headers={"Origin": "http://frontend"})
    exposed = {value.strip().lower() for value in response.headers["access-control-expose-headers"].split(",")}
    assert {"x-user-message-id", "x-user-message-index"} <= exposed
    assert response.status_code == 200
    assert response.content == b"data: answer\n\n"
    assert response.headers["X-User-Message-Id"] == "60"
    assert response.headers["X-User-Message-Index"] == "8"


@pytest.mark.parametrize("method,path,target", [
    ("GET", "/api/model/list", "management"),
    ("POST", "/api/agent/run", "runtime"),
    ("POST", "/api/agent/runner", None),
    ("POST", "/api/file/storage", "management"),
    ("GET", "/api/file/storage", "management"),
    ("POST", "/nb/v1/chat/run", "runtime"),  # real owning service, alias retired
    ("GET", "/api/nb/a2a/test/.well-known/agent-card.json", "management"),
    ("GET", "/api/voice/stt/ws", None),
    ("GET", "/api/internal/thread-capacity", None),
    ("POST", "/api/agent/internal/northbound/run", None),
    ("GET", "/not-an-api", None),
])
def test_routes(method, path, target):
    assert select_upstream(method, path) == target


@pytest.mark.asyncio
async def test_http_preserves_body_query_status_and_cookies():
    seen = []

    async def upstream(request):
        seen.append(request)
        assert await request.aread() == b"payload"
        return httpx.Response(409, stream=httpx.ByteStream(b"event: token\n\n"), headers=[
            ("content-type", "text/event-stream"), ("set-cookie", "a=1"), ("set-cookie", "b=2")])

    app = create_gateway_app(authentication=False, transport=httpx.MockTransport(upstream))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://edge") as client:
            response = await client.post("/api/agent/run?q=a%2Fb&q=2", content=b"payload")
            denied = await client.post("/api/agent/internal/northbound/run")
    assert response.status_code == 409
    assert response.content == b"event: token\n\n"
    assert response.headers.get_list("set-cookie") == ["a=1", "b=2"]
    assert seen[0].url.query == b"q=a%2Fb&q=2"
    assert denied.status_code == 404
    assert len(seen) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("error,status", [(httpx.ConnectError, 502), (httpx.ReadTimeout, 504), (httpx.PoolTimeout, 504)])
async def test_upstream_errors(error, status):
    calls = []

    async def upstream(request):
        calls.append(request)
        raise error("secret upstream detail")

    app = create_gateway_app(authentication=False, transport=httpx.MockTransport(upstream))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://edge") as client:
            response = await client.get("/api/model/list")
    assert response.status_code == status
    assert "secret" not in response.text
    assert len(calls) == 1


@pytest.mark.parametrize("origin", ["ftp://host", "http://user:pass@host", "http://host/path", "http://host?q=1"])
def test_reject_invalid_upstream(origin):
    with pytest.raises(ValueError):
        create_gateway_app(authentication=False, upstreams={"management": origin})
