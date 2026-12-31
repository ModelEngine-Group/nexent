# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D2-008: write operations are restricted to managers; read stays open."""

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, unique_name

CASE_ID = "GROUP-TREE-API-D2-008"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D2")]


async def test_non_admin_write_rejected(tenant_a_admin, tenant_a_user):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as admin_api:
        fixture = GroupFixture(admin_api, tenant)
        try:
            created = await fixture.create(unique_name("gh-d2008-target"))
            assert created.status_code == 201, created.text
            group_id = created.json()["data"]["group_id"]
            async with admin_client(tenant_a_user.access_token) as user_api:
                create = await user_api.post("/groups", json={"tenant_id": tenant, "group_name": unique_name("gh-d2008-x")})
                update = await user_api.put(f"/groups/{group_id}", json={"group_name": unique_name("gh-d2008-y")})
                move = await user_api.put(f"/groups/{group_id}/parent", json={"parent_group_id": None})
                delete = await user_api.delete(f"/groups/{group_id}")
                for response in (create, update, move, delete):
                    assert response.status_code == 401, response.text
            write_case_evidence(CASE_ID, {"non_admin_create": create.status_code, "non_admin_update": update.status_code,
                                          "non_admin_move": move.status_code, "non_admin_delete": delete.status_code})
        finally:
            await fixture.cleanup()


async def test_admin_write_and_user_read(tenant_a_admin, tenant_a_user):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as admin_api:
        fixture = GroupFixture(admin_api, tenant)
        try:
            created = await fixture.create(unique_name("gh-d2008-admin"))
            assert created.status_code == 201, created.text
            async with admin_client(tenant_a_user.access_token) as user_api:
                read = await user_api.post("/groups/tree", json={"tenant_id": tenant})
                assert read.status_code == 200, read.text
            write_case_evidence(CASE_ID, {"admin_create": 201, "user_tree_read": 200})
        finally:
            await fixture.cleanup()