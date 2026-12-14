# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D2-007: member and default-group endpoints keep their existing contracts."""

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, unique_name

CASE_ID = "GROUP-TREE-API-D2-007"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D2")]


async def test_member_endpoints_unchanged(tenant_a_admin, tenant_a_user):
    tenant = tenant_a_admin.tenant_id
    member = tenant_a_user.user_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            created = await fixture.create(unique_name("gh-d2007-members"))
            assert created.status_code == 201, created.text
            group_id = created.json()["data"]["group_id"]

            added = await api.post(f"/groups/{group_id}/members", json={"user_id": member})
            assert added.status_code == 200, added.text
            listed = await api.get(f"/groups/{group_id}/members")
            assert listed.status_code == 200, listed.text
            assert member in {m["id"] for m in listed.json()["data"]}
            removed = await api.delete(f"/groups/{group_id}/members/{member}")
            assert removed.status_code == 200, removed.text
            updated = await api.put(f"/groups/{group_id}/members", json={"user_ids": [member]})
            assert updated.status_code == 200, updated.text
            assert updated.json()["data"]["total_members"] == 1
            write_case_evidence(CASE_ID, {"member_add": 200, "member_query": 200,
                                          "member_remove": 200, "member_batch_update": 200})
        finally:
            await fixture.cleanup()


async def test_default_group_view_unchanged(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        viewed = await api.get(f"/groups/tenants/{tenant}/default")
        assert viewed.status_code == 200, viewed.text
        data = viewed.json()["data"]
        assert data["tenant_id"] == tenant
        assert "default_group_id" in data
        write_case_evidence(CASE_ID, {"default_group_view": 200, "default_group_id": data["default_group_id"]})