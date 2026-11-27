# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""D2 quota contracts against the deployed config service."""

from __future__ import annotations

import pytest

from shared.auth import sign_in
from shared.http import assert_status, client
from shared.factories.tenant import with_isolated_accounts
from shared.factories.platform_capacity import (
    begin_capacity_probe, capacity_gb_from_overview, restore_capacity_probe,
)


STAGE = pytest.mark.stage("D2")


async def _platform_manager():
    for alias in ("super_admin", "asset_owner"):
        try:
            return await sign_in(alias)
        except (KeyError, RuntimeError):
            continue
    pytest.skip("API requires a super_admin or asset_owner entry in config/users.yaml")












@STAGE
@pytest.mark.case_id("API-042")
@pytest.mark.asyncio
@with_isolated_accounts
async def test_platform_manager_can_set_and_remove_tenant_hard_quota(tenant_a_admin) -> None:
    manager = await _platform_manager()
    path = f"/platform/quota/tenants/{tenant_a_admin.tenant_id}"
    async with client("config", token=manager.access_token) as api:
        # The hard limit must fit the remaining allocatable platform capacity,
        # otherwise the backend correctly rejects the write with 409
        # PlatformCapacityExceeded. When no platform capacity is configured the
        # backend skips the ceiling check entirely and the full 1 TB request is
        # valid.
        overview = await api.get("/platform/quota/overview")
        assert_status(overview, 200)
        capacity_bytes = overview.json().get("platform_capacity_bytes")
        if capacity_bytes is None:
            requested_mb = 1048576
        else:
            remaining_bytes = overview.json().get("remaining_allocatable_bytes")
            if remaining_bytes is None:
                raise RuntimeError("platform overview omitted remaining_allocatable_bytes")
            remaining_mb = int(remaining_bytes) // (1024 * 1024)
            if remaining_mb < 1:
                pytest.skip("platform capacity is fully allocated; no room for a tenant hard quota")
            requested_mb = min(1048576, remaining_mb)
        set_limit = await api.put(path, json={"hard_limit_mb": requested_mb})
        assert_status(set_limit, 200)
        assert set_limit.json()["tenant_id"] == tenant_a_admin.tenant_id
        removed = await api.delete(path)
        assert_status(removed, 200)










