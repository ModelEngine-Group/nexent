# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D3-004: deleting an empty group soft-deletes the real PostgreSQL row."""

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, unique_name
from shared.postgres import postgres_scalar

CASE_ID = "GROUP-TREE-API-D3-004"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D3")]


async def test_delete_empty_group_soft_deletes_in_database(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            created = await fixture.create(unique_name("gh-d3004-empty"))
            assert created.status_code == 201, created.text
            group_id = created.json()["data"]["group_id"]
            deleted = await api.delete(f"/groups/{group_id}")
            assert deleted.status_code == 200, deleted.text
            flag = postgres_scalar(
                f"SELECT delete_flag FROM nexent.tenant_group_info_t WHERE group_id={group_id}")
            assert flag == "Y"
            tree = await api.post("/groups/tree", json={"tenant_id": tenant})
            assert tree.status_code == 200, tree.text
            assert group_id not in {row["group_id"] for row in tree.json()["data"]}
            write_case_evidence(CASE_ID, {"delete": 200, "db_delete_flag": flag, "excluded_from_tree": True})
        finally:
            await fixture.cleanup()