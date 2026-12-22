# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI, Request

from contracts.constants import environment
from gateway.application import create_gateway_app
from gateway.utils.configuration import GatewaySettings
from permission.identity.middleware import GatewayIdentityMiddleware

CARD = "/nb/a2a/example/.well-known/agent-card.json"
KEY = "local-gateway-agent-card-unit-signing-key"


@pytest.fixture
def edge(monkeypatch):
    monkeypatch.setattr(environment, "GATEWAY_SIGNING_SECRET", KEY)
    management = FastAPI()
    management.add_middleware(GatewayIdentityMiddleware, audience="management", required=True)

    @management.get("/{path:path}")
    async def entry(request: Request):
        return {
            "base": getattr(request.state, "public_base_url", None),
            "path": request.url.path,
            "raw_web_base": request.headers.get("x-nexent-web-base"),
        }

    @asynccontextmanager
    async def connect(origin="http://gateway:5013"):
        app = create_gateway_app(
            settings=GatewaySettings(signing_secret=KEY),
            transport=httpx.ASGITransport(app=management),
            identity_lookup=lambda _: pytest.fail("Card reads must not look up user credentials"),
        )
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=origin) as client:
                yield client

    return connect


@pytest.mark.parametrize("alias,web_base", [
    ("", "https://192.0.2.42:3000/nexent"),
    ("/api", "http://portal.example:30000/team/web"),
    ("", "https://[::1]:3000"),
])
async def test_web_card_carries_only_its_verified_public_base(edge, alias, web_base):
    path = alias + CARD
    async with edge() as client:
        response = await client.get("/_web" + path, headers={
            "host": httpx.URL(web_base).netloc.decode(),
            "x-nexent-web-base": web_base,
            "x-forwarded-proto": "http",
        })
    assert response.status_code == 200
    assert response.json() == {"base": web_base, "path": path, "raw_web_base": None}


@pytest.mark.parametrize("origin,alias", [
    ("http://gateway:5013", ""), ("https://[::1]:30013", "/api"),
])
async def test_direct_card_uses_transport_and_host(edge, origin, alias):
    async with edge(origin) as client:
        response = await client.get(alias + CARD, headers={
            "x-nexent-web-base": "https://example.test/team",
            "x-forwarded-host": "example.test",
        })
    assert response.status_code == 200
    assert response.json() == {"base": origin, "path": alias + CARD, "raw_web_base": None}


@pytest.mark.parametrize("bases", [
    [], ["http://gateway:5013", "http://gateway:5013"],
    ["http://other.example"], ["ftp://gateway:5013/team"], ["https://gateway:5013/../ui"],
    ["https://gateway:5013/team?query"], ["https://gateway:5013/team#part"],
])
async def test_web_card_rejects_ambiguous_or_invalid_entry(edge, bases):
    async with edge() as client:
        result = await client.get("/_web" + CARD, headers=[("x-nexent-web-base", base) for base in bases])
    assert result.status_code == 400


@pytest.mark.parametrize("hosts", [
    ["gateway", "public.example"], ["host/user"], ["user@host"], ["host:70000"], ["host:0"], ["[bad::address]"],
])
async def test_direct_card_requires_a_single_valid_authority(edge, hosts):
    async with edge() as client:
        response = await client.get(CARD, headers=[("host", authority) for authority in hosts])
    assert response.status_code == 400


async def test_public_base_is_limited_to_card_reads(edge):
    async with edge() as client:
        health = await client.get("/nb/v1/health", headers={"x-nexent-web-base": "http://gateway:5013/team"})
        unrelated = await client.get("/_web/nb/v1/health")
        post = await client.post("/_web" + CARD)
        trailing_slash = await client.get("/_web" + CARD + "/")
    assert health.json() == {"base": None, "path": "/nb/v1/health", "raw_web_base": None}
    assert unrelated.status_code == post.status_code == trailing_slash.status_code == 404
