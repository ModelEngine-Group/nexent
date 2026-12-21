# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exact recovery allowlist and common credential policy."""

import httpx
import pytest

from gateway.application import create_gateway_app
from gateway.utils.configuration import GatewaySettings
from permission.identity.policy import allows_pending_password_change


@pytest.mark.parametrize(("method", "path"), [
    ("POST", "/api/user/signin"),
    ("POST", "/api/user/refresh_token"),
    ("POST", "/user/logout"),
    ("GET", "/user/current_user_info"),
    ("GET", "/api/user/current_user_id"),
    ("PUT", "/user/password"),
])
def test_recovery_routes_are_allowed_by_method_and_path(method, path):
    assert allows_pending_password_change(method, path)
    assert not allows_pending_password_change("DELETE", path)
    assert not allows_pending_password_change(method, path + "/other")


@pytest.mark.asyncio
async def test_flagged_api_key_denied_before_upstream_and_restored_after_flag_change():
    principal = {"user_id": "user", "tenant_id": "tenant", "role": "USER", "kind": "api_key",
                 "must_change_password": True}
    calls = []

    async def identity_lookup(query):
        assert query["kind"] == "api_key"
        return dict(principal)

    async def upstream(request):
        calls.append(request.url.path)
        return httpx.Response(200, stream=httpx.ByteStream(b'{}'))

    settings = GatewaySettings(jwt_secret="local-unit-test-only-signing-key")
    app = create_gateway_app(settings=settings, authentication=True, identity_lookup=identity_lookup,
                             transport=httpx.MockTransport(upstream))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gateway") as client:
            response = await client.get("/api/nb/v1/models", headers={"Authorization": "Bearer test-key"})
            assert response.status_code == 403
            assert response.json()["code"] == "PASSWORD_CHANGE_REQUIRED"
            assert calls == []

            principal["must_change_password"] = False
            response = await client.get("/api/nb/v1/models", headers={"Authorization": "Bearer test-key"})
            assert response.status_code == 200
            assert calls == ["/api/nb/v1/models"]
