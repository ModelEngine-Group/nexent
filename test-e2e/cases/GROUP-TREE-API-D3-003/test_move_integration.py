# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D3-003: a move rewrites the whole active subtree's paths in PostgreSQL."""

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, unique_name
from shared.postgres import postgres_scalar

CASE_ID = "GROUP-TREE-API-D3-003"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D3")]


async def _create(fixture, name, parent=None):
    response = await fixture.create(name, parent=parent)
    assert response.status_code == 201, response.text
    return response.json()["data"]["group_id"]


def _db_path(group_id):
    return postgres_scalar(f"SELECT group_path FROM nexent.tenant_group_info_t WHERE group_id={group_id}")


async def test_move_updates_subtree_paths_in_database(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            old_parent = await _create(fixture, unique_name("gh-d3003-old"))
            new_parent = await _create(fixture, unique_name("gh-d3003-new"))
            moving = await _create(fixture, unique_name("gh-d3003-m"), parent=old_parent)
            child = await _create(fixture, unique_name("gh-d3003-c"), parent=moving)
            grand = await _create(fixture, unique_name("gh-d3003-g"), parent=child)
            unrelated = await _create(fixture, unique_name("gh-d3003-u"), parent=old_parent)

            moved = await api.put(f"/groups/{moving}/parent", json={"parent_group_id": new_parent})
            assert moved.status_code == 200, moved.text
            assert moved.json()["data"]["updated_count"] == 3

            assert _db_path(moving) == f"/{new_parent}/{moving}/"
            assert _db_path(child) == f"/{new_parent}/{moving}/{child}/"
            assert _db_path(grand) == f"/{new_parent}/{moving}/{child}/{grand}/"
            assert _db_path(unrelated) == f"/{old_parent}/{unrelated}/"
            assert _db_path(old_parent) == f"/{old_parent}/"
            write_case_evidence(CASE_ID, {"updated_count": 3, "moving": _db_path(moving),
                                          "unrelated_unchanged": _db_path(unrelated)})
        finally:
            await fixture.cleanup()