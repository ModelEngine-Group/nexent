# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D5-004: concurrent moves of same-name groups under one target persist exactly one."""

import asyncio

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, literal, unique_name
from shared.postgres import postgres_scalar

CASE_ID = "GROUP-TREE-API-D5-004"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D5")]


async def _create(fixture, name, parent=None):
    response = await fixture.create(name, parent=parent)
    assert response.status_code == 201, response.text
    return response.json()["data"]["group_id"]


async def test_concurrent_move_same_name_yields_one(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            target = await _create(fixture, unique_name("gh-d5004-target"))
            p1 = await _create(fixture, unique_name("gh-d5004-p1"))
            p2 = await _create(fixture, unique_name("gh-d5004-p2"))
            name = unique_name("gh-d5004-same")
            a = await _create(fixture, name, parent=p1)
            b = await _create(fixture, name, parent=p2)
            responses = await asyncio.gather(
                api.put(f"/groups/{a}/parent", json={"parent_group_id": target}),
                api.put(f"/groups/{b}/parent", json={"parent_group_id": target}),
            )
            assert sorted(r.status_code for r in responses) == [200, 400], [r.status_code for r in responses]
            persisted = int(postgres_scalar(
                "SELECT count(*) FROM nexent.tenant_group_info_t WHERE tenant_id=" + literal(tenant)
                + " AND group_name=" + literal(name) + " AND parent_group_id=" + str(target)
                + " AND delete_flag='N'"))
            assert persisted == 1
            write_case_evidence(CASE_ID, {"statuses": sorted(r.status_code for r in responses),
                                          "persisted_under_target": persisted})
        finally:
            await fixture.cleanup()