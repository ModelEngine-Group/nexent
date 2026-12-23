# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify proxy transport separately from deployed Repository business routes."""
from __future__ import annotations

from contextlib import ExitStack
import os
from urllib.parse import urlsplit, urlunsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import httpx
import pytest

from gateway.application import create_gateway_app
from gateway.utils.configuration import GatewaySettings
from shared.asset_registry import AutomationInfrastructureError
from shared.candidate_web import candidate_web, docker_host, serve
from shared.config import load_yaml, service_url
from shared.http import DEFAULT_TIMEOUT, assert_status

CASE_ID = "API-AUTO-8CFB0598A62F2E58"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D3")]


def _frontend_api_base():
    environment = load_yaml("environment.yaml")
    address = os.environ.get("NEXENT_FRONTEND_URL") or environment.get("base_url")
    if not address:
        raise AutomationInfrastructureError("environment.yaml base_url is required for the deployed frontend")
    parsed = urlsplit(address)
    path = parsed.path.rstrip("/")
    locale = str(environment.get("locale") or "").replace("_", "-")
    # The browser base URL can include /zh or /en; retain any deployment base path.
    if path.rsplit("/", 1)[-1].lower() in {locale.lower(), locale.split("-")[0].lower()} - {""}:
        path = path.rsplit("/", 1)[0]
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def _upstream_api_base() -> str:
    """The /api-prefixed business routes live at the Gateway root.

    service_url("config") is the helper base for unprefixed Management paths and
    already carries /api when requests enter through the Gateway; comparing the
    frontend proxy against that base would double the prefix.
    """
    parsed = urlsplit(service_url("config"))
    path = parsed.path.rstrip("/")
    if path.endswith("/api"):
        path = path[: -len("/api")]
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def target(request):
    raw_path = request.scope["raw_path"].decode("ascii")
    query = request.scope["query_string"].decode("ascii")
    return raw_path + ("?" + query if query else "")


def test_market_repository_proxy_topology_and_degradation(tmp_path):
    backend = FastAPI()
    receipts = []
    forwarded = []
    statuses = {"agent": 200, "skill": 403, "agent/tags": 404}

    @backend.get("/api/repository/{route:path}")
    async def repository(route: str, request: Request):
        receipt = {"method": request.method, "target": target(request)}
        receipts.append(receipt)
        return JSONResponse(receipt, status_code=statuses[route], headers={"X-Probe-Upstream": "management"})

    bind_address, container_host = docker_host()
    prefix = os.environ.get("NEXENT_STATIC_WEB_BASE_PATH", "").rstrip("/")
    with ExitStack() as management, ExitStack() as gateway:
        port = management.enter_context(serve(backend))
        settings = GatewaySettings(management_url=f"http://127.0.0.1:{port}", auth_enabled=False, web_base_path=prefix)
        # Only the case-owned Management address is reachable from this Gateway.
        edge = create_gateway_app(settings=settings, upstreams={"management": settings.management_url})

        @edge.middleware("http")
        async def record_browser_request(request: Request, call_next):
            forwarded.append((request.method, target(request)))
            return await call_next(request)

        edge_port = gateway.enter_context(serve(edge, bind_address))
        with candidate_web(CASE_ID, tmp_path, container_host, edge_port, prefix) as (web, _):
            paths = (
                ("/api/repository/agent?tag=general&page=1&tag=two%2Btags", 200),
                ("/api/repository/skill?tag_predicates=%5B%7B%22x%22%3A1%7D%5D", 403),
                ("/api/repository/agent/tags?tag=a%2Fb", 404),
            )
            for path, status in paths:
                response = web.get(path)
                expected = {"method": "GET", "target": path}
                assert response.status_code == status
                assert response.headers["x-probe-upstream"] == "management"
                assert response.json() == expected
                assert receipts[-1] == expected
            market = "/api/market/agents?tag=general&page=1"
            rejected = web.get(market)
            assert rejected.status_code == 404 and rejected.json() == {"detail": "Not found"}
            assert forwarded == [("GET", "/_web" + path) for path, _ in paths] + [("GET", "/_web" + market)]
            assert len(receipts) == len(paths)

            management.close()
            unavailable = web.get(paths[0][0])
            assert unavailable.status_code == 502 and unavailable.json() == {"detail": "Upstream unavailable"}
            management.enter_context(serve(backend, port=port))
            gateway.close()
            for path in (market, paths[0][0]):
                assert web.get(path).status_code == 502
            gateway.enter_context(serve(edge, bind_address, edge_port))
            restored = web.get(paths[0][0])
            assert restored.status_code == 200 and restored.json() == {"method": "GET", "target": paths[0][0]}
            assert restored.headers["x-probe-upstream"] == "management"
            rejected = web.get(market)
            assert rejected.status_code == 404 and rejected.json() == {"detail": "Not found"}
            assert len(receipts) == len(paths) + 1


async def test_deployed_repository_and_market(tenant_a_admin):
    headers = {"Authorization": f"Bearer {tenant_a_admin.access_token}"}
    async with httpx.AsyncClient(
        base_url=_frontend_api_base(),
        headers=headers, timeout=DEFAULT_TIMEOUT,
        follow_redirects=False,
    ) as frontend, httpx.AsyncClient(
        base_url=_upstream_api_base(), headers=headers, timeout=DEFAULT_TIMEOUT,
        follow_redirects=False,
    ) as backend:
        for route, expected in (
            ("/api/repository/agent", 200), ("/api/repository/skill", 200),
            ("/api/repository/agent/tags", 200), ("/api/repository/skill/tags", 200),
            ("/api/repository/agent?tag=general&page=1&page_size=10", 200),
            ("/api/repository/skill?tag_predicates=%5B%5D", 200),
            # Missing definition_id/value_ids is an invalid filter, not a valid 200 request.
            ("/api/repository/skill?tag_predicates=%5B%7B%22resource_type%22%3A%22skill%22%7D%5D", 400),
            ("/api/market/agents", None), ("/api/market/tags", None), ("/api/market/categories", None),
        ):
            direct = await backend.get(route)
            forwarded = await frontend.get(route)
            if expected is not None:
                assert_status(direct, expected)
            assert forwarded.status_code == direct.status_code, f"proxy status differs for {route}"
            assert "application/json" in forwarded.headers.get("content-type", "")
            assert forwarded.json() == direct.json(), f"proxy payload differs for {route}"
            for response in (direct, forwarded):
                assert tenant_a_admin.access_token not in response.text
                if tenant_a_admin.refresh_token:
                    assert tenant_a_admin.refresh_token not in response.text
            print(f"{route}: upstream={direct.status_code}, frontend={forwarded.status_code}")
