# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D5-001: concurrent same-name creation under one parent yields exactly one group."""

import asyncio

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, literal, unique_name
from shared.postgres import postgres_scalar

CASE_ID = "GROUP-TREE-API-D5-001"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D5")]


async def test_concurrent_create_same_name_yields_one(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            parent = await fixture.create(unique_name("gh-d5001-parent"))
            assert parent.status_code == 201, parent.text
            parent_id = parent.json()["data"]["group_id"]
            name = unique_name("gh-d5001-same")
            body = {"tenant_id": tenant, "group_name": name, "parent_group_id": parent_id}
            responses = await asyncio.gather(*(api.post("/groups", json=body) for _ in range(6)))
            created = [r for r in responses if r.status_code == 201]
            rejected = [r for r in responses if r.status_code == 400]
            assert len(created) == 1, [r.status_code for r in responses]
            assert len(rejected) == 5
            for group_id in [r.json()["data"]["group_id"] for r in created]:
                fixture.created.append(group_id)
                fixture.names.append(name)
            persisted = int(postgres_scalar(
                "SELECT count(*) FROM nexent.tenant_group_info_t WHERE tenant_id=" + literal(tenant)
                + " AND group_name=" + literal(name) + " AND parent_group_id=" + str(parent_id)
                + " AND delete_flag='N'"))
            assert persisted == 1
            write_case_evidence(CASE_ID, {"created_201": len(created), "rejected_400": len(rejected),
                                          "persisted_rows": persisted})
        finally:
            await fixture.cleanup()