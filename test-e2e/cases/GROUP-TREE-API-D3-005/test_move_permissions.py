# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D3-005: a move leaves direct memberships and member counts unchanged."""

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, literal, unique_name
from shared.postgres import postgres_sql

CASE_ID = "GROUP-TREE-API-D3-005"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D3")]


def _direct_groups(user_id):
    rows = postgres_sql(
        "SELECT group_id FROM nexent.tenant_group_user_t WHERE user_id=" + literal(user_id)
        + " AND delete_flag='N' ORDER BY group_id")
    return [int(line) for line in rows.splitlines() if line.strip()]


async def test_move_preserves_membership_and_counts(tenant_a_admin, tenant_a_user):
    tenant = tenant_a_admin.tenant_id
    member = tenant_a_user.user_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            old_parent = await fixture.create(unique_name("gh-d3005-old"))
            assert old_parent.status_code == 201, old_parent.text
            old_parent_id = old_parent.json()["data"]["group_id"]
            moving = await fixture.create(unique_name("gh-d3005-m"), parent=old_parent_id, user_ids=[member])
            assert moving.status_code == 201, moving.text
            moving_id = moving.json()["data"]["group_id"]
            new_parent = await fixture.create(unique_name("gh-d3005-new"))
            assert new_parent.status_code == 201, new_parent.text
            new_parent_id = new_parent.json()["data"]["group_id"]

            before_groups = _direct_groups(member)
            before_tree = await api.post("/groups/tree", json={"tenant_id": tenant})
            before_count = next(r["user_count"] for r in before_tree.json()["data"] if r["group_id"] == moving_id)
            assert moving_id in before_groups and before_count == 1

            moved = await api.put(f"/groups/{moving_id}/parent", json={"parent_group_id": new_parent_id})
            assert moved.status_code == 200, moved.text

            after_groups = _direct_groups(member)
            after_tree = await api.post("/groups/tree", json={"tenant_id": tenant})
            after_count = next(r["user_count"] for r in after_tree.json()["data"] if r["group_id"] == moving_id)
            # Hierarchy is organizational only: direct memberships and counts are the permission
            # inputs and must be identical before and after the move.
            assert after_groups == before_groups
            assert after_count == before_count == 1
            write_case_evidence(CASE_ID, {"direct_groups_before": before_groups, "direct_groups_after": after_groups,
                                          "user_count_before": before_count, "user_count_after": after_count})
        finally:
            await fixture.cleanup()