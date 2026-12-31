# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise account usernames from Gateway through Management and PostgreSQL."""

import asyncio
from datetime import datetime, timedelta

import httpx
import pytest

from local_auth_http import bearer
from managed_user_http import management_app
from user_import_http import import_client, native_runtime, runtime, user_admin

pytestmark = [pytest.mark.case_id("AUTH-LOCAL-D3-001"), pytest.mark.stage("D3")]


@pytest.mark.asyncio
async def test_gateway_account_usernames(import_client):
    from gateway.application import create_gateway_app
    from gateway.utils.configuration import load_settings
    from permission.identity.middleware import GatewayIdentityMiddleware
    from infrastructure.rdb.client import get_db_session
    from management.db.identity.account import get_account_by_email
    from management.db.models import TenantInvitationCode

    with get_db_session() as session:
        session.add(TenantInvitationCode(
            tenant_id="tenant-other", invitation_code="OTHER-INVITE", group_ids="[]",
            capacity=10, expiry_date=datetime.utcnow() + timedelta(days=1), status="IN_USE",
            code_type="USER_INVITE", roles=["USER"], created_by="test", updated_by="test", delete_flag="N",
        ))

    management = management_app()
    management.add_middleware(GatewayIdentityMiddleware, audience="management", required=True)

    async def forward(request):
        def send():
            async def downstream_request():
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=management)) as downstream:
                    response = await downstream.send(request)
                    return httpx.Response(
                        response.status_code, headers=response.headers, stream=httpx.ByteStream(response.content),
                    )
            return asyncio.run(downstream_request())
        return await asyncio.to_thread(send)

    gateway_app = create_gateway_app(
        settings=load_settings(), transport=httpx.MockTransport(forward), authentication=True,
    )
    async with gateway_app.router.lifespan_context(gateway_app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gateway_app), base_url="http://gateway") as gateway:
            password = "FixturePassword123"

            async def signup(email, username, invite="NATIVE-INVITE"):
                return await gateway.post("/api/user/signup", json={
                    "email": email, "username": username, "password": password, "invite_code": invite,
                })

            async def login(**identifier):
                return await gateway.post("/api/user/signin", json={**identifier, "password": password})

            first, second = await asyncio.gather(
                signup("username-owner@example.com", " Global User "),
                signup("username-other@example.com", "global user", "OTHER-INVITE"),
            )
            success, conflict = (first, second) if first.status_code == 200 else (second, first)
            assert success.status_code == 200, success.text
            assert conflict.status_code == 409 and conflict.json()["message"] == "USERNAME_ALREADY_EXISTS"
            identity = success.json()["data"]["user"]
            old_account = get_account_by_email(identity["email"])
            other = await signup("unrelated-profile@example.com", "Unrelated")
            assert other.status_code == 200, other.text
            other_account = get_account_by_email("unrelated-profile@example.com")
            assert (await signup("invalid-username@example.com", "looks@like.email")).status_code == 400
            assert (await gateway.put("/api/user/username", json={"username": "No Session"})).status_code == 401

            signed = await login(username="GLOBAL USER")
            assert signed.status_code == 200, signed.text
            headers = bearer(signed.json()["data"]["session"]["access_token"])
            other_id = other.json()["data"]["user"]["id"]
            targeted = await gateway.put("/api/user/username", headers=headers, json={
                "username": "Wrong Target", "user_id": other_id,
            })
            assert targeted.status_code == 422
            taken = await gateway.put("/api/user/username", headers=headers, json={"username": "uNRELATED"})
            assert taken.status_code == 409 and taken.json()["message"] == "USERNAME_ALREADY_EXISTS"
            changed = await gateway.put("/api/user/username", headers=headers, json={"username": "  Renamed 用户  "})
            assert changed.status_code == 200 and changed.json()["data"]["username"] == "Renamed 用户"
            profile = await gateway.get("/api/user/current_user_info", headers=headers)
            assert profile.json()["data"]["user"]["username"] == "Renamed 用户"
            assert (await login(username="global user")).status_code == 401
            assert (await login(username="renamed 用户")).json()["data"]["user"]["id"] == identity["id"]
            assert (await login(email=identity["email"])).json()["data"]["user"]["id"] == identity["id"]
            wrong = await gateway.post("/api/user/signin", json={"username": "renamed 用户", "password": "wrong"})
            assert wrong.status_code == 401
            updated = get_account_by_email(identity["email"])
            assert updated["password_hash"] == old_account["password_hash"] and updated["roles"] == old_account["roles"]
            assert get_account_by_email(other_account["email"]) == other_account
