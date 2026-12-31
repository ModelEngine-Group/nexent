# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D2-001: POST /groups/tree returns the full tenant set and enforces read scope."""

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, literal, unique_name
from shared.postgres import postgres_scalar

CASE_ID = "GROUP-TREE-API-D2-001"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D2")]

TREE_FIELDS = {"group_id", "group_name", "group_description", "parent_group_id", "group_path", "user_count"}


async def test_tree_returns_full_tenant_set(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            top = await fixture.create(unique_name("gh-d2001-top"))
            assert top.status_code == 201, top.text
            top_id = top.json()["data"]["group_id"]
            child = await fixture.create(unique_name("gh-d2001-child"), parent=top_id)
            assert child.status_code == 201, child.text
            child_id = child.json()["data"]["group_id"]
            grand = await fixture.create(unique_name("gh-d2001-grand"), parent=child_id)
            assert grand.status_code == 201, grand.text
            grand_id = grand.json()["data"]["group_id"]

            response = await api.post("/groups/tree", json={"tenant_id": tenant})
            assert response.status_code == 200, response.text
            body = response.json()
            rows = body["data"]
            db_count = int(postgres_scalar(
                "SELECT count(*) FROM nexent.tenant_group_info_t WHERE tenant_id="
                + literal(tenant) + " AND delete_flag='N'"))
            assert body["total"] == len(rows) == db_count
            by_id = {row["group_id"]: row for row in rows}
            for group_id in (top_id, child_id, grand_id):
                assert group_id in by_id
                assert TREE_FIELDS <= set(by_id[group_id])
            assert by_id[top_id]["parent_group_id"] is None
            assert by_id[child_id]["parent_group_id"] == top_id
            assert by_id[child_id]["group_path"] == f"/{top_id}/{child_id}/"
            assert by_id[grand_id]["group_path"] == f"/{top_id}/{child_id}/{grand_id}/"
            write_case_evidence(CASE_ID, {"tree_total": body["total"], "db_active_count": db_count,
                                          "created": [top_id, child_id, grand_id]})
        finally:
            await fixture.cleanup()


async def test_tree_role_and_tenant_scope(tenant_a_user, tenant_b_admin):
    async with admin_client(tenant_a_user.access_token) as api:
        own = await api.post("/groups/tree", json={"tenant_id": tenant_a_user.tenant_id})
        assert own.status_code == 200, own.text
        cross = await api.post("/groups/tree", json={"tenant_id": tenant_b_admin.tenant_id})
        assert cross.status_code == 403, cross.text
    write_case_evidence(CASE_ID, {"same_tenant_read": own.status_code, "cross_tenant_read": cross.status_code})