# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D5-003: concurrent renames to one sibling name persist exactly one group."""

import asyncio

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, literal, unique_name
from shared.postgres import postgres_scalar

CASE_ID = "GROUP-TREE-API-D5-003"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D5")]


async def test_concurrent_rename_same_name_yields_one(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            parent = await fixture.create(unique_name("gh-d5003-parent"))
            assert parent.status_code == 201, parent.text
            parent_id = parent.json()["data"]["group_id"]
            first = await fixture.create(unique_name("gh-d5003-a"), parent=parent_id)
            second = await fixture.create(unique_name("gh-d5003-b"), parent=parent_id)
            assert first.status_code == 201 and second.status_code == 201
            first_id = first.json()["data"]["group_id"]
            second_id = second.json()["data"]["group_id"]
            target = unique_name("gh-d5003-target")
            responses = await asyncio.gather(
                api.put(f"/groups/{first_id}", json={"group_name": target}),
                api.put(f"/groups/{second_id}", json={"group_name": target}),
            )
            assert sorted(r.status_code for r in responses) == [200, 400], [r.status_code for r in responses]
            persisted = int(postgres_scalar(
                "SELECT count(*) FROM nexent.tenant_group_info_t WHERE tenant_id=" + literal(tenant)
                + " AND group_name=" + literal(target) + " AND parent_group_id=" + str(parent_id)
                + " AND delete_flag='N'"))
            assert persisted == 1
            write_case_evidence(CASE_ID, {"statuses": sorted(r.status_code for r in responses), "persisted_rows": persisted})
        finally:
            await fixture.cleanup()