# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D5-002: non-manager and cross-tenant writes are rejected without state change."""

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, literal, unique_name
from shared.postgres import postgres_scalar

CASE_ID = "GROUP-TREE-API-D5-002"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D5")]


async def test_unauthorized_and_cross_tenant_writes_rejected(tenant_a_admin, tenant_a_user, tenant_b_admin):
    tenant_a = tenant_a_admin.tenant_id
    tenant_b = tenant_b_admin.tenant_id
    async with admin_client(tenant_b_admin.access_token) as b_api:
        b_fixture = GroupFixture(b_api, tenant_b)
        try:
            b_parent = await b_fixture.create(unique_name("gh-d5002-bparent"))
            assert b_parent.status_code == 201, b_parent.text
            b_parent_id = b_parent.json()["data"]["group_id"]

            async with admin_client(tenant_a_user.access_token) as user_api:
                name = unique_name("gh-d5002-escalate")
                create = await user_api.post("/groups", json={"tenant_id": tenant_a, "group_name": name})
                assert create.status_code == 401, create.text
                escalated_rows = int(postgres_scalar(
                    "SELECT count(*) FROM nexent.tenant_group_info_t WHERE tenant_id=" + literal(tenant_a)
                    + " AND group_name=" + literal(name)))
                assert escalated_rows == 0

            async with admin_client(tenant_a_admin.access_token) as a_api:
                a_fixture = GroupFixture(a_api, tenant_a)
                try:
                    cross_name = unique_name("gh-d5002-cross")
                    cross = await a_fixture.create(cross_name, parent=b_parent_id)
                    assert cross.status_code == 400, cross.text
                    assert "does not belong to tenant" in cross.json()["detail"]
                    cross_rows = int(postgres_scalar(
                        "SELECT count(*) FROM nexent.tenant_group_info_t WHERE tenant_id=" + literal(tenant_a)
                        + " AND group_name=" + literal(cross_name)))
                    assert cross_rows == 0
                    write_case_evidence(CASE_ID, {"non_admin_create": 401, "cross_tenant_create": 400,
                                                  "escalated_rows": escalated_rows, "cross_rows": cross_rows})
                finally:
                    await a_fixture.cleanup()
        finally:
            await b_fixture.cleanup()