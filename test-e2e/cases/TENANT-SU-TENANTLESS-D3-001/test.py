# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""The platform SU belongs to no business tenant, so tenant deletion cannot reach it."""

import json
import os
import uuid
from pathlib import Path

import pytest

from shared.auth import sign_in
from shared.http import assert_status, client


SENTINEL_TENANTS = {"", "tenant_id", "asset_owner_tenant_id"}
CASE_ID = "TENANT-SU-TENANTLESS-D3-001"


def _payload(response):
    value = response.json()
    return value.get("data", value) if isinstance(value, dict) else value


async def _member_ids(identity, tenant_id: str) -> set[str]:
    """Collect every member id, paging so a later page cannot hide the SU."""
    collected: set[str] = set()
    page = 1
    while True:
        async with client("config", token=identity.access_token) as api:
            response = await api.post(
                "/users/list", json={"tenant_id": tenant_id, "page": page, "page_size": 100}
            )
        assert_status(response, 200)
        body = response.json()
        rows = body.get("data") or []
        if isinstance(rows, dict):
            rows = rows.get("users") or []
        collected.update(str(row.get("user_id") or row.get("id")) for row in rows)
        total = int(body.get("total") or len(collected))
        if not rows or len(collected) >= total:
            return collected
        page += 1


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage("D3")
@pytest.mark.asyncio
async def test_super_admin_is_tenantless_and_survives_tenant_deletion():
    before = await sign_in("super_admin")
    resolved = str(before.tenant_id or "")
    assert resolved not in SENTINEL_TENANTS, (
        f"super_admin resolved to {resolved!r}; an active real tenant is required"
    )

    # Pre-fix the SU membership carried this tenant's id, so the SU was listed
    # as an ordinary member and every tenant cascade selected it.
    assert str(before.user_id) not in await _member_ids(before, resolved), (
        "super_admin is exposed as a member of its resolved tenant"
    )

    async with client("config", token=before.access_token) as api:
        created = await api.post("/tenants", json={
            "tenant_name": f"su-tenantless-{uuid.uuid4().hex[:8]}",
            "skill_ids": [], "skill_names": [], "locale": "zh",
        })
    assert_status(created, 201)
    scratch = str(_payload(created)["tenant_id"])

    deleted_status = None
    try:
        assert str(before.user_id) not in await _member_ids(before, scratch), (
            "super_admin is exposed as a member of a newly created tenant"
        )

        async with client("config", token=before.access_token) as api:
            deleted = await api.delete(f"/tenants/{scratch}")
        deleted_status = deleted.status_code
        assert_status(deleted, 200)
        assert str(_payload(deleted).get("tenant_id")) == scratch
    finally:
        if deleted_status != 200:
            async with client("config", token=before.access_token) as api:
                await api.delete(f"/tenants/{scratch}")

    after = await sign_in("super_admin")
    assert after.access_token, "super_admin received no token after a tenant was deleted"
    assert str(after.user_id) == str(before.user_id), "super_admin identity changed"
    assert str(after.tenant_id or "") not in SENTINEL_TENANTS, (
        "super_admin lost its real tenant context after a tenant deletion"
    )

    evidence = Path(os.environ["RESULT_DIR"]) / CASE_ID
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "summary.json").write_text(
        json.dumps(
            {
                "case_id": CASE_ID,
                "resolved_tenant": resolved,
                "scratch_tenant": scratch,
                "su_listed_as_member": False,
                "delete_status": deleted_status,
                "relogin_succeeded": True,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )