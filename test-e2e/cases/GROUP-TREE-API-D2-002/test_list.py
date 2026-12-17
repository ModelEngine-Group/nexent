# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D2-002: POST /groups/list keeps pagination/search and adds hierarchy fields."""

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, unique_name

CASE_ID = "GROUP-TREE-API-D2-002"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D2")]

ROW_FIELDS = {"group_id", "group_name", "group_description", "parent_group_id", "group_path", "user_count"}


async def test_list_retains_pagination_and_adds_hierarchy_fields(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            top = await fixture.create(unique_name("gh-d2002-top"))
            assert top.status_code == 201, top.text
            top_id = top.json()["data"]["group_id"]
            child_name = unique_name("gh-d2002-child")
            child = await fixture.create(child_name, parent=top_id)
            assert child.status_code == 201, child.text
            child_id = child.json()["data"]["group_id"]

            paged = await api.post("/groups/list", json={"tenant_id": tenant, "page": 1, "page_size": 10})
            assert paged.status_code == 200, paged.text
            paged_body = paged.json()
            assert "pagination" in paged_body
            assert paged_body["pagination"]["page"] == 1
            for row in paged_body["data"]:
                assert ROW_FIELDS <= set(row)

            unpaged = await api.post("/groups/list", json={"tenant_id": tenant})
            assert unpaged.status_code == 200, unpaged.text
            unpaged_body = unpaged.json()
            assert "pagination" not in unpaged_body
            assert unpaged_body["total"] == len(unpaged_body["data"])

            searched = await api.post("/groups/list", json={"tenant_id": tenant, "search": child_name})
            assert searched.status_code == 200, searched.text
            found = {row["group_id"]: row for row in searched.json()["data"]}
            assert child_id in found
            assert found[child_id]["parent_group_id"] == top_id
            assert found[child_id]["group_path"] == f"/{top_id}/{child_id}/"
            write_case_evidence(CASE_ID, {"paged_total": paged_body["total"], "unpaged_total": unpaged_body["total"],
                                          "search_hits": len(found)})
        finally:
            await fixture.cleanup()