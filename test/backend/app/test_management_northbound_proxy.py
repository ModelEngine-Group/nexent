# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Real local Gateway-to-Management Northbound HTTP contract verification.

External business collaborators use the existing Northbound route fixtures.
No database, provider, or deployed model acceptance is claimed.
"""

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from test.backend.app import test_northbound_base_app as fixtures
from test.backend.gateway.test_edge_integration import serve
from gateway.application import create_gateway_app


@pytest.mark.asyncio
async def test_card_uses_verified_public_base_and_revalidates_per_entry(mocker):
    card = mocker.patch(
        "management.api.northbound.routes.a2a_server_service.get_agent_card",
        side_effect=lambda *, endpoint_id, base_url, use_northbound: {
            "supportedInterfaces": [{"url": f"{base_url}/nb/a2a/{endpoint_id}/v1"}],
        },
    )
    public_base = "https://192.0.2.1:3000/team/web"

    async def verified_app(scope, receive, send):
        scope.setdefault("state", {})["public_base_url"] = public_base
        await fixtures.app(scope, receive, send)

    path = "/nb/a2a/demo/.well-known/agent-card.json"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=verified_app), base_url="http://management:5010",
    ) as client:
        first = await client.get(path)
        assert first.status_code == 200
        assert first.json()["supportedInterfaces"][0]["url"] == public_base + "/nb/a2a/demo/v1"
        tag = first.headers["etag"]
        assert tag.startswith('"') and tag.endswith('"')
        for validator in (tag, tag[1:-1], f'"stale", W/{tag}', "*"):
            cached = await client.get(path, headers={"If-None-Match": validator})
            assert cached.status_code == 304
            assert cached.content == b""
            assert cached.headers["etag"] == tag
            assert "private" in cached.headers["cache-control"]

        public_base = "https://agents.example:30000/team/web"
        changed = await client.get(path, headers={"If-None-Match": tag})
        assert changed.status_code == 200
        assert changed.json()["supportedInterfaces"][0]["url"] == public_base + "/nb/a2a/demo/v1"
        assert changed.headers["etag"] != tag

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=fixtures.app), base_url="http://management:5010",
    ) as client:
        direct = await client.get(path, headers={"X-Forwarded-Host": "other.example"})
        assert direct.status_code == 200
        card.assert_called_with(endpoint_id="demo", base_url="http://management:5010", use_northbound=True)


@pytest.mark.local_only
@pytest.mark.asyncio
async def test_gateway_forwards_original_northbound_and_a2a_paths_to_management():
    with (
        patch("management.api.northbound.routes.a2a_server_service.get_agent_card",
              return_value={"name": "management-owned-agent", "version": "1.0"}),
        patch.object(fixtures.northbound_base_app_module, "start_system_configuration", new=AsyncMock()),
        patch.object(fixtures.northbound_base_app_module, "stop_system_configuration", new=AsyncMock()),
        patch.object(fixtures.northbound_base_app_module, "recover_northbound_tasks_on_startup", new=AsyncMock()),
        serve(fixtures.app) as management_port,
    ):
        origin = f"http://127.0.0.1:{management_port}"
        app = create_gateway_app(authentication=False, upstreams={"management": origin, "runtime": origin, "northbound": origin})
        with serve(app) as gateway_port:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{gateway_port}", trust_env=False) as client:
                for prefix in ("", "/api"):
                    health = await client.get(prefix + "/nb/v1/health")
                    assert health.status_code == 200
                    assert health.json() == {"status": "healthy", "service": "northbound-api"}
                    card = await client.get(prefix + "/nb/a2a/endpoint/.well-known/agent-card.json")
                    assert card.status_code == 200
                    assert card.json()["name"] == "management-owned-agent"
                denied = await client.get("/api/internal/thread-capacity")
                assert denied.status_code == 404
                wrong_method = await client.delete("/nb/v1/health")
                assert wrong_method.status_code == 404
