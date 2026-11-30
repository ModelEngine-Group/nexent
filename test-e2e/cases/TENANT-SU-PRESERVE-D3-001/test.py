# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Deleting the tenant that hosts the platform SU must not disable that account."""

import json
import os
from pathlib import Path

import pytest

from shared.auth import sign_in
from shared.http import assert_status, client


SENTINEL_TENANTS = {"", "tenant_id", "asset_owner_tenant_id"}
CASE_ID = "TENANT-SU-PRESERVE-D3-001"


def _payload(response):
    value = response.json()
    return value.get("data", value) if isinstance(value, dict) else value


async def _visible_tenants(identity) -> set[str]:
    async with client("config", token=identity.access_token) as api:
        response = await api.post("/tenants/tenant-list", json={"page": 1, "page_size": 500})
    assert_status(response, 200)
    rows = _payload(response) or []
    return {str(row["tenant_id"]) for row in rows if row.get("tenant_id")}


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage("D3")
@pytest.mark.asyncio
async def test_deleting_host_tenant_preserves_and_relocates_super_admin():
    before = await sign_in("super_admin")
    home_tenant = str(before.tenant_id or "")
    assert home_tenant not in SENTINEL_TENANTS, (
        "super_admin must occupy a real business tenant; "
        f"got {home_tenant!r}, which no tenant-delete cascade can reach"
    )
    tenants_before = await _visible_tenants(before)
    assert home_tenant in tenants_before, "SU home tenant is not listed as a real tenant"

    async with client("config", token=before.access_token) as api:
        deleted = await api.delete(f"/tenants/{home_tenant}")
    assert_status(deleted, 200)
    assert str(_payload(deleted).get("tenant_id")) == home_tenant

    # A fresh credential grant is the defect detector: the pre-fix cascade cleared
    # password_hash and disabled password login, so this sign-in returned 401.
    after = await sign_in("super_admin")
    assert after.access_token, "super_admin received no token after its host tenant was deleted"
    assert str(after.user_id) == str(before.user_id), "super_admin identity changed"

    new_tenant = str(after.tenant_id or "")
    assert new_tenant not in SENTINEL_TENANTS, (
        f"super_admin was left without a real tenant context: {new_tenant!r}"
    )
    assert new_tenant != home_tenant, "super_admin still points at the deleted tenant"

    tenants_after = await _visible_tenants(after)
    assert new_tenant in tenants_after, "super_admin relocation target is not an active tenant"
    assert home_tenant not in tenants_after, "deleted tenant is still listed"
    assert tenants_before - {home_tenant} <= tenants_after, (
        f"cascade removed unrelated tenants: {sorted(tenants_before - {home_tenant} - tenants_after)}"
    )

    evidence = Path(os.environ["RESULT_DIR"]) / CASE_ID
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "summary.json").write_text(
        json.dumps(
            {
                "case_id": CASE_ID,
                "deleted_tenant": home_tenant,
                "relocation_tenant": new_tenant,
                "tenants_before": sorted(tenants_before),
                "tenants_after": sorted(tenants_after),
                "delete_status": deleted.status_code,
                "relogin_succeeded": True,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )