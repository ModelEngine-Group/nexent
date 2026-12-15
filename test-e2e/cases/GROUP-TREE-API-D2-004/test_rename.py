# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D2-004: PUT /groups/{id} enforces sibling-scoped name uniqueness on rename."""

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, unique_name

CASE_ID = "GROUP-TREE-API-D2-004"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D2")]


async def test_rename_same_parent_and_top_level_rejected(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            parent = await fixture.create(unique_name("gh-d2004-parent"))
            assert parent.status_code == 201, parent.text
            parent_id = parent.json()["data"]["group_id"]
            name_a = unique_name("gh-d2004-a")
            child_a = await fixture.create(name_a, parent=parent_id)
            assert child_a.status_code == 201, child_a.text
            child_b = await fixture.create(unique_name("gh-d2004-b"), parent=parent_id)
            assert child_b.status_code == 201, child_b.text
            child_b_id = child_b.json()["data"]["group_id"]
            clash = await api.put(f"/groups/{child_b_id}", json={"group_name": name_a})
            assert clash.status_code == 400, clash.text
            assert "already exists under this parent" in clash.json()["detail"]

            top_name = unique_name("gh-d2004-top")
            top1 = await fixture.create(top_name)
            assert top1.status_code == 201, top1.text
            top2 = await fixture.create(unique_name("gh-d2004-top2"))
            assert top2.status_code == 201, top2.text
            top_clash = await api.put(f"/groups/{top2.json()['data']['group_id']}", json={"group_name": top_name})
            assert top_clash.status_code == 400, top_clash.text
            write_case_evidence(CASE_ID, {"sibling_rename": 400, "top_level_rename": 400})
        finally:
            await fixture.cleanup()


async def test_rename_different_parent_allowed(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            p1 = await fixture.create(unique_name("gh-d2004-p1"))
            p2 = await fixture.create(unique_name("gh-d2004-p2"))
            assert p1.status_code == 201 and p2.status_code == 201
            p1_id, p2_id = p1.json()["data"]["group_id"], p2.json()["data"]["group_id"]
            shared_name = unique_name("gh-d2004-nursing")
            c1 = await fixture.create(shared_name, parent=p1_id)
            c2 = await fixture.create(unique_name("gh-d2004-other"), parent=p2_id)
            assert c1.status_code == 201 and c2.status_code == 201
            c2_id = c2.json()["data"]["group_id"]
            # Renaming under a different parent to a name used elsewhere is allowed.
            allowed = await api.put(f"/groups/{c2_id}", json={"group_name": shared_name})
            assert allowed.status_code == 200, allowed.text
            write_case_evidence(CASE_ID, {"different_parent_rename": 200})
        finally:
            await fixture.cleanup()