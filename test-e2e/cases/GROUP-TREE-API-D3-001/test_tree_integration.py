# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D3-001: the tree endpoint reflects real PostgreSQL hierarchy rows."""

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, literal, unique_name
from shared.postgres import postgres_scalar

CASE_ID = "GROUP-TREE-API-D3-001"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D3")]


async def test_tree_reflects_real_database_rows(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            top = await fixture.create(unique_name("gh-d3001-top"))
            assert top.status_code == 201, top.text
            top_id = top.json()["data"]["group_id"]
            child = await fixture.create(unique_name("gh-d3001-child"), parent=top_id)
            assert child.status_code == 201, child.text
            child_id = child.json()["data"]["group_id"]
            grand = await fixture.create(unique_name("gh-d3001-grand"), parent=child_id)
            assert grand.status_code == 201, grand.text
            grand_id = grand.json()["data"]["group_id"]
            extra = await fixture.create(unique_name("gh-d3001-extra"))
            assert extra.status_code == 201, extra.text
            extra_id = extra.json()["data"]["group_id"]
            removed = await api.delete(f"/groups/{extra_id}")
            assert removed.status_code == 200, removed.text

            response = await api.post("/groups/tree", json={"tenant_id": tenant})
            assert response.status_code == 200, response.text
            rows = {row["group_id"]: row for row in response.json()["data"]}
            db_count = int(postgres_scalar(
                "SELECT count(*) FROM nexent.tenant_group_info_t WHERE tenant_id="
                + literal(tenant) + " AND delete_flag='N'"))
            assert response.json()["total"] == db_count == len(rows)
            assert extra_id not in rows
            for group_id, expected_path in ((top_id, f"/{top_id}/"),
                                            (child_id, f"/{top_id}/{child_id}/"),
                                            (grand_id, f"/{top_id}/{child_id}/{grand_id}/")):
                db_path = postgres_scalar(
                    f"SELECT group_path FROM nexent.tenant_group_info_t WHERE group_id={group_id}")
                assert db_path == expected_path == rows[group_id]["group_path"]
            write_case_evidence(CASE_ID, {"tree_total": response.json()["total"], "db_active_count": db_count,
                                          "soft_deleted_excluded": extra_id})
        finally:
            await fixture.cleanup()