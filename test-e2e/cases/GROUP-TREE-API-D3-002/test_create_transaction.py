# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D3-002: an invalid initial member aborts creation leaving no group row."""

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import admin_client, literal, unique_name
from shared.postgres import postgres_scalar

CASE_ID = "GROUP-TREE-API-D3-002"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D3")]


async def test_create_with_invalid_member_leaves_no_group(tenant_a_admin, tenant_a_user):
    tenant = tenant_a_admin.tenant_id
    name = unique_name("gh-d3002-atomic")
    async with admin_client(tenant_a_admin.access_token) as api:
        # One valid member and one identifier that is not a member of the tenant.
        rejected = await api.post("/groups", json={
            "tenant_id": tenant, "group_name": name,
            "user_ids": [tenant_a_user.user_id, "gh-d3002-not-a-tenant-member"],
        })
        assert rejected.status_code == 400, rejected.text
        assert "does not belong to tenant" in rejected.json()["detail"]
        group_rows = int(postgres_scalar(
            "SELECT count(*) FROM nexent.tenant_group_info_t WHERE tenant_id=" + literal(tenant)
            + " AND group_name=" + literal(name)))
        assert group_rows == 0
        write_case_evidence(CASE_ID, {"rejection": 400, "group_rows_with_name": group_rows})