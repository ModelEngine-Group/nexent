# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D3: use imported credentials through the real gateway and account store."""

import httpx
import pytest

from local_auth_http import bearer
from managed_user_http import create_user, management_app
from user_import_http import PATH, TENANT, import_client, native_runtime, runtime, user_admin, workbook

pytestmark = [pytest.mark.case_id("USER-IMPORT-D3-004"), pytest.mark.stage("D3")]


@pytest.mark.asyncio
async def test_gateway_requires_password_change_for_both_import_password_sources(import_client):
    from gateway.application import create_gateway_app
    from gateway.utils.configuration import load_settings
    from permission.identity.middleware import GatewayIdentityMiddleware

    client, _ = import_client
    _, admin = create_user(client, "gateway-import-admin", "ADMIN")
    management = management_app()
    management.add_middleware(GatewayIdentityMiddleware, audience="management", required=True)

    async def forward(request):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=management)) as downstream:
            response = await downstream.send(request)
            return httpx.Response(response.status_code, headers=response.headers, stream=httpx.ByteStream(response.content))

    app = create_gateway_app(settings=load_settings(), transport=httpx.MockTransport(forward), authentication=True)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gateway") as gateway:
            headers = bearer(admin)
            params = {"tenant_id": TENANT}
            response = await gateway.post(PATH + "/preview", headers=headers, params=params, content=workbook([
                ("Supplied", "gateway-supplied@example.com", "", "", "SuppliedPassword345"),
                ("Generated", "gateway-generated@example.com", "DEV", "", ""),
            ]))
            assert response.status_code == 200, response.text
            batch_id = response.json()["data"]["batch_id"]
            result = await gateway.post(f"{PATH}/{batch_id}/execute", headers=headers, params=params)
            assert result.status_code == 200, result.text
            rows = result.json()["data"]["rows"]
            assert [row["roles"] for row in rows] == ["USER", "DEV"]
            for imported in rows:
                login = await gateway.post("/api/user/signin", json={
                    "email": imported["email"], "password": imported["password"],
                })
                assert login.status_code == 200, login.text
                data = login.json()["data"]
                assert data["user"]["must_change_password"] is True
                user_headers = bearer(data["session"]["access_token"])
                profile = await gateway.get("/api/user/current_user_info", headers=user_headers)
                assert profile.status_code == 200
                assert profile.json()["data"]["user"]["username"] == imported["name"]
                blocked = await gateway.get("/api/user/session", headers=user_headers)
                assert blocked.status_code == 403 and blocked.json()["code"] == "PASSWORD_CHANGE_REQUIRED"
                changed = await gateway.put("/api/user/password", headers=user_headers, json={
                    "old_password": imported["password"], "new_password": "PersonalPassword456",
                })
                assert changed.status_code == 200, changed.text
                replacement = bearer(changed.json()["data"]["session"]["access_token"])
                assert (await gateway.get("/api/user/session", headers=replacement)).status_code == 200
            assert (await gateway.delete(f"{PATH}/{batch_id}", headers=headers, params=params)).status_code == 204
