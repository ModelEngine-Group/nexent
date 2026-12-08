# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D2-005: PUT /groups/{id}/parent moves a subtree and enforces move rejections."""

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, unique_name

CASE_ID = "GROUP-TREE-API-D2-005"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D2")]


async def _create(api, fixture, name, parent=None):
    response = await fixture.create(name, parent=parent)
    assert response.status_code == 201, response.text
    return response.json()["data"]["group_id"]


async def test_move_field_required_and_null_top(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            parent_id = await _create(api, fixture, unique_name("gh-d2005-p"))
            child_id = await _create(api, fixture, unique_name("gh-d2005-c"), parent=parent_id)
            missing = await api.put(f"/groups/{child_id}/parent", json={})
            assert missing.status_code == 422, missing.text
            to_top = await api.put(f"/groups/{child_id}/parent", json={"parent_group_id": None})
            assert to_top.status_code == 200, to_top.text
            assert to_top.json()["data"]["parent_group_id"] is None
            assert to_top.json()["data"]["group_path"] == f"/{child_id}/"
            write_case_evidence(CASE_ID, {"missing_field": 422, "null_to_top": 200})
        finally:
            await fixture.cleanup()


async def test_move_success_result(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            old_parent = await _create(api, fixture, unique_name("gh-d2005-old"))
            new_parent = await _create(api, fixture, unique_name("gh-d2005-new"))
            moving = await _create(api, fixture, unique_name("gh-d2005-m"), parent=old_parent)
            moved = await api.put(f"/groups/{moving}/parent", json={"parent_group_id": new_parent})
            assert moved.status_code == 200, moved.text
            data = moved.json()["data"]
            assert data["group_id"] == moving
            assert data["parent_group_id"] == new_parent
            assert data["group_path"] == f"/{new_parent}/{moving}/"
            assert data["updated_count"] >= 1
            write_case_evidence(CASE_ID, {"move_result": data})
        finally:
            await fixture.cleanup()


async def test_move_rejections(tenant_a_admin, tenant_b_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            root = await _create(api, fixture, unique_name("gh-d2005-root"))
            child = await _create(api, fixture, unique_name("gh-d2005-child"), parent=root)
            cycle = await api.put(f"/groups/{root}/parent", json={"parent_group_id": child})
            assert cycle.status_code == 400, cycle.text
            assert "under itself or its descendants" in cycle.json()["detail"]
            self_move = await api.put(f"/groups/{root}/parent", json={"parent_group_id": root})
            assert self_move.status_code == 400, self_move.text

            target = await _create(api, fixture, unique_name("gh-d2005-target"))
            dup_name = unique_name("gh-d2005-dup")
            await _create(api, fixture, dup_name, parent=target)
            mover = await _create(api, fixture, dup_name, parent=root)
            sibling = await api.put(f"/groups/{mover}/parent", json={"parent_group_id": target})
            assert sibling.status_code == 400, sibling.text
            assert "already exists under this parent" in sibling.json()["detail"]

            # A four-level chain plus a two-level subtree relocated under it exceeds five levels.
            chain = root
            for level in range(2, 5):
                chain = await _create(api, fixture, unique_name(f"gh-d2005-l{level}"), parent=chain)
            sub_root = await _create(api, fixture, unique_name("gh-d2005-sub"))
            await _create(api, fixture, unique_name("gh-d2005-subchild"), parent=sub_root)
            depth = await api.put(f"/groups/{sub_root}/parent", json={"parent_group_id": chain})
            assert depth.status_code == 400, depth.text
            assert "exceed the 5-level limit" in depth.json()["detail"]
            write_case_evidence(CASE_ID, {"cycle": 400, "self": 400, "sibling": 400, "depth": 400})
        finally:
            await fixture.cleanup()

    async with admin_client(tenant_b_admin.access_token) as b_api:
        b_fixture = GroupFixture(b_api, tenant_b_admin.tenant_id)
        try:
            b_parent = await _create(b_api, b_fixture, unique_name("gh-d2005-bparent"))
            async with admin_client(tenant_a_admin.access_token) as a_api:
                a_fixture = GroupFixture(a_api, tenant_a_admin.tenant_id)
                try:
                    a_group = await _create(a_api, a_fixture, unique_name("gh-d2005-agroup"))
                    cross = await a_api.put(f"/groups/{a_group}/parent", json={"parent_group_id": b_parent})
                    assert cross.status_code == 400, cross.text
                    assert "does not belong to tenant" in cross.json()["detail"]
                    write_case_evidence(CASE_ID, {"cross_tenant_move": 400})
                finally:
                    await a_fixture.cleanup()
        finally:
            await b_fixture.cleanup()