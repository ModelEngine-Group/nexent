# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify invitation expiry updates against the running Management API."""

import uuid

import pytest

from shared.asset_registry import mark_asset_state
from shared.factories.ownership import register_owned_http
from shared.http import assert_status, client


@pytest.mark.stage("D2")
@pytest.mark.case_id("INVITATION-EXPIRY-D2-001")
@pytest.mark.asyncio
async def test_clear_invitation_expiry(tenant_a_admin) -> None:
    expired_date = "2000-01-01"
    new_date = "2099-01-02"
    code = f"EXPIRY{uuid.uuid4().hex[:12].upper()}"
    path = f"/invitations/{code}"

    async with client("config", token=tenant_a_admin.access_token) as admin:
        created = await admin.post(
            "/invitations",
            json={
                "tenant_id": tenant_a_admin.tenant_id,
                "roles": ["USER"],
                "invitation_code": code,
                "capacity": 2,
                "expiry_date": expired_date,
            },
        )
        assert_status(created, 201)
        try:
            register_owned_http(tenant_a_admin, "owned_invitations", code, path)
            async with client("config") as anonymous:
                detail = await anonymous.get(path)
                assert_status(detail, 200)
                invitation = detail.json()["data"]
                assert invitation["expiry_date"].split("T")[0] == expired_date
                assert invitation["status"] == "EXPIRE"
                available = await anonymous.get(f"{path}/available")
                assert_status(available, 200)
                assert available.json()["data"]["available"] is False

                assert_status(await admin.put(path, json={"capacity": 3}), 200)
                detail = await anonymous.get(path)
                assert_status(detail, 200)
                invitation = detail.json()["data"]
                assert invitation["expiry_date"].split("T")[0] == expired_date
                assert invitation["status"] == "EXPIRE"
                assert invitation["capacity"] == 3

                assert_status(await admin.put(path, json={"expiry_date": None}), 200)
                detail = await anonymous.get(path)
                assert_status(detail, 200)
                invitation = detail.json()["data"]
                assert invitation["expiry_date"] is None
                assert invitation["status"] == "IN_USE"
                assert invitation["capacity"] == 3
                available = await anonymous.get(f"{path}/available")
                assert_status(available, 200)
                assert available.json()["data"]["available"] is True

                assert_status(await admin.put(path, json={"expiry_date": new_date}), 200)
                detail = await anonymous.get(path)
                assert_status(detail, 200)
                assert detail.json()["data"]["expiry_date"].split("T")[0] == new_date
        finally:
            assert_status(await admin.delete(path), 200)
            assert_status(await admin.get(path), 404)
            mark_asset_state("owned_invitations", code, "DELETED")
