# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D3: Gateway identity snapshots, signed Management requests and PostgreSQL."""

import httpx
import pytest

from local_auth_http import bearer, native_runtime, runtime
from managed_user_http import INITIAL_PASSWORD, create_user, management_app, user_admin

pytestmark = [pytest.mark.case_id("AUTH-USER-ADMIN-D3-001"), pytest.mark.stage("D3")]


@pytest.mark.asyncio
async def test_password_restriction_follows_real_credential_state_and_session_rotation(user_admin):
    from sqlalchemy import text

    from gateway.application import create_gateway_app
    from gateway.utils.configuration import load_settings
    from permission.identity.middleware import GatewayIdentityMiddleware
    from infrastructure.rdb.client import get_db_session
    from management.db.identity.account import get_account

    uid, prior_access = create_user(user_admin, "pending-change")
    with get_db_session() as db:
        db.execute(text("UPDATE nexent.user_account_t SET must_change_password = true WHERE user_id = :uid"), {"uid": uid})
        db.execute(text("""
            INSERT INTO nexent.user_token_info_t (token_id, user_id, access_key, created_by, updated_by, delete_flag)
            VALUES (1, :uid, 'pending-password-fixture-key', :uid, :uid, 'N')
        """), {"uid": uid})

    downstream = management_app()
    downstream.add_middleware(GatewayIdentityMiddleware, audience="management", required=True)
    seen = []

    async def dispatch(request):
        seen.append(request.url.path)
        if request.url.path == "/api/nb/v1/models":
            return httpx.Response(200, stream=httpx.ByteStream(b'{"models":[]}'))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=downstream)) as service:
            response = await service.send(request)
            return httpx.Response(response.status_code, headers=response.headers,
                                  stream=httpx.ByteStream(response.content))

    app = create_gateway_app(settings=load_settings(), transport=httpx.MockTransport(dispatch), authentication=True)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gateway") as client:
            login = await client.post("/api/user/signin", json={
                "email": "pending-change@example.com", "password": INITIAL_PASSWORD,
            })
            assert login.status_code == 200, login.text
            assert login.json()["data"]["user"]["must_change_password"] is True
            session = login.json()["data"]["session"]
            authorization = bearer(session["access_token"])
            info = await client.get("/api/user/current_user_info", headers=authorization)
            assert info.json()["data"]["user"]["must_change_password"] is True
            assert (await client.get("/api/user/current_user_id", headers=authorization)).status_code == 200
            logout_login = await client.post("/api/user/signin", json={
                "email": "pending-change@example.com", "password": INITIAL_PASSWORD,
            })
            assert logout_login.status_code == 200
            logout_auth = bearer(logout_login.json()["data"]["session"]["access_token"])
            assert (await client.post("/api/user/logout", headers=logout_auth)).status_code == 200
            assert (await client.get("/api/user/current_user_id", headers=logout_auth)).status_code == 401

            for path, headers in (
                ("/api/user/session", authorization),
                ("/api/nb/v1/models", bearer("pending-password-fixture-key")),
            ):
                denied = await client.get(path, headers=headers)
                assert denied.status_code == 403
                assert denied.json()["code"] == "PASSWORD_CHANGE_REQUIRED"
                assert path not in seen

            runtime_path = "/api/voice/connectivity"
            denied = await client.post(runtime_path, headers=authorization, json={})
            assert denied.status_code == 403 and denied.json()["code"] == "PASSWORD_CHANGE_REQUIRED"
            assert runtime_path not in seen

            wrong = await client.put("/api/user/password", headers=authorization, json={
                "old_password": "WrongPassword234", "new_password": "ChangedPassword234",
            })
            assert wrong.status_code == 400 and wrong.json()["code"] == "110104"
            assert get_account(uid)["must_change_password"] is True
            still_denied = await client.get("/api/user/session", headers=authorization)
            assert still_denied.status_code == 403
            assert still_denied.json()["code"] == "PASSWORD_CHANGE_REQUIRED"

            refreshed = await client.post("/api/user/refresh_token", headers=authorization,
                                          json={"refresh_token": session["refresh_token"]})
            assert refreshed.status_code == 200, refreshed.text
            authorization = bearer(refreshed.json()["data"]["session"]["access_token"])
            result = await client.put("/api/user/password", headers=authorization, json={
                "old_password": INITIAL_PASSWORD, "new_password": "ChangedPassword234",
            })
            assert result.status_code == 200, result.text
            assert get_account(uid)["must_change_password"] is False
            assert (await client.get("/api/user/session", headers=bearer(prior_access))).status_code == 401
            replacement = bearer(result.json()["data"]["session"]["access_token"])
            assert (await client.get("/api/user/session", headers=replacement)).status_code == 200
            assert (await client.get("/api/nb/v1/models", headers=bearer("pending-password-fixture-key"))).status_code == 200
            assert (await client.post("/api/user/logout", headers=replacement)).status_code == 200
