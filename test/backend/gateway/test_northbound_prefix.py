# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Northbound aliases share canonical routing, credentials and request signatures."""

from contextlib import asynccontextmanager

import httpx
import pytest

from gateway.application import create_gateway_app
from gateway.utils.configuration import GatewaySettings
from permission.identity.protocol import IDENTITY_HEADER, IdentityError, verify_identity

KEY = "gateway-northbound-prefix-unit-signing-key"
SUMMARY = "/nb/v1/monitoring/agents/summary"


@pytest.fixture
def edge():
    @asynccontextmanager
    async def connect(*, excluded=()):
        lookups, reached = [], []

        async def identity(query):
            lookups.append(query)
            if query["access_key"] != "fixture-key":
                raise IdentityError("Invalid fixture key")
            return {"user_id": "user", "tenant_id": "tenant", "role": "USER", "kind": "api_key"}

        async def upstream(request):
            audience = {5010: "management", 5014: "runtime", 5016: "ops"}[request.url.port]
            principal = verify_identity(request.headers[IDENTITY_HEADER], audience, request.method,
                                        request.url.path, request.url.query, key=KEY)
            assert principal["kind"] == "api_key" and principal["tenant_id"] == "tenant"
            reached.append((audience, request.method, request.url.raw_path, await request.aread()))
            return httpx.Response(200, stream=httpx.ByteStream(b'{}'))

        app = create_gateway_app(
            settings=GatewaySettings(signing_secret=KEY, nb_excluded_capabilities=excluded),
            identity_lookup=identity, transport=httpx.MockTransport(upstream),
        )
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://edge") as client:
                yield client, lookups, reached

    return connect


@pytest.mark.parametrize("method,path,target,body", [
    ("GET", SUMMARY, "ops", b""),
    ("POST", "/nb/v1/chat/run", "runtime", b'{"input":"fixture"}'),
    ("GET", "/nb/v1/file/download/report%20one.txt", "management", b""),
    ("DELETE", "/nb/v1/conversations/42", "management", b""),
])
async def test_aliases_preserve_canonical_signed_request(edge, method, path, target, body):
    query = "?key=a%2Fb&key=x%2By&empty="
    async with edge() as (client, lookups, reached):
        for prefix in ("", "/api"):
            response = await client.request(method, prefix + path + query, content=body,
                                            headers={"Authorization": "Bearer fixture-key"})
            assert response.status_code == 200
            assert reached[-1] == (target, method, (path + query).encode(), body)
        assert len(reached) == len(lookups) == 2
        assert all(row["kind"] == "api_key" for row in lookups)


@pytest.mark.parametrize("prefix", ["", "/api"])
@pytest.mark.parametrize("authorization", [None, "Bearer invalid-key"])
async def test_aliases_require_a_valid_api_key_even_with_cookie(edge, prefix, authorization):
    async with edge() as (client, lookups, reached):
        headers = {"Cookie": "nexent_access_token=fixture-key"}
        if authorization:
            headers["Authorization"] = authorization
        response = await client.get(prefix + SUMMARY, headers=headers)
        assert response.status_code == 401
        assert reached == []
        assert len(lookups) == int(authorization is not None)


@pytest.mark.parametrize("path", [
    "/api/nb/v1/not-registered", "/api/nb/v1/internal/secret",
    "/api/nb//v1/monitoring/agents/summary", "/api/nb/v1/file/download/a%2Fb",
    "/api/nb/v1/file/download/a%252Fb", "/api/nb/v1/file/download/a%5Cb",
    "/api/api/nb/v1/monitoring/agents/summary", "/api/nbx/v1/monitoring/agents/summary",
    "/_web/api/nb/v1/monitoring/agents/summary",
])
async def test_invalid_or_unregistered_aliases_fail_before_identity(edge, path):
    async with edge() as (client, lookups, reached):
        assert (await client.get(path, headers={"Authorization": "Bearer fixture-key"})).status_code == 404
        assert lookups == reached == []


@pytest.mark.parametrize("prefix", ["", "/api"])
async def test_aliases_respect_capability_exclusions_and_methods(edge, prefix):
    async with edge(excluded=("monitoring.agents.summary",)) as (client, lookups, reached):
        response = await client.get(prefix + SUMMARY, headers={"Authorization": "Bearer fixture-key"})
        assert response.status_code == 404
        assert lookups == reached == []
    async with edge() as (client, lookups, reached):
        assert (await client.post(prefix + SUMMARY)).status_code == 404
        response = await client.options(prefix + SUMMARY, headers={
            "Origin": "http://frontend", "Access-Control-Request-Method": "GET",
        })
        assert response.status_code == 200
        assert lookups == reached == []


@pytest.mark.parametrize("excluded_prefix", ["", "/api"])
@pytest.mark.parametrize("method,path,template", [
    ("GET", "/nb/v1/models", "/nb/v1/models"),
    ("GET", SUMMARY, SUMMARY),
    ("DELETE", "/nb/v1/conversations/42", "/nb/v1/conversations/{conversation_id}"),
])
async def test_path_exclusions_disable_both_prefixes(edge, caplog, excluded_prefix, method, path, template):
    async with edge(excluded=(excluded_prefix + template,)) as (client, lookups, reached):
        for prefix in ("", "/api"):
            response = await client.request(method, prefix + path,
                                            headers={"Authorization": "Bearer fixture-key"})
            assert response.status_code == 404
            assert lookups == reached == []
        assert not any("matched nothing" in record.message for record in caplog.records)
        response = await client.get("/nb/v1/agents", headers={"Authorization": "Bearer fixture-key"})
        assert response.status_code == 200
        assert len(lookups) == len(reached) == 1
