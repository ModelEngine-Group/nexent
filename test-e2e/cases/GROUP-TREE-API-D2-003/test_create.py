# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D2-003: POST /groups creates with parent/members and enforces hierarchy rejections."""

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, unique_name

CASE_ID = "GROUP-TREE-API-D2-003"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D2")]


async def test_create_with_parent_and_members(tenant_a_admin, tenant_a_user):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            parent = await fixture.create(unique_name("gh-d2003-parent"))
            assert parent.status_code == 201, parent.text
            parent_id = parent.json()["data"]["group_id"]
            child = await fixture.create(unique_name("gh-d2003-child"), parent=parent_id,
                                         user_ids=[tenant_a_user.user_id])
            assert child.status_code == 201, child.text
            data = child.json()["data"]
            child_id = data["group_id"]
            assert data["parent_group_id"] == parent_id
            assert data["group_path"] == f"/{parent_id}/{child_id}/"
            members = await api.get(f"/groups/{child_id}/members")
            assert members.status_code == 200, members.text
            assert tenant_a_user.user_id in {m["id"] for m in members.json()["data"]}
            write_case_evidence(CASE_ID, {"created_child": child_id, "parent": parent_id, "member_bound": True})
        finally:
            await fixture.cleanup()


async def test_create_sibling_and_depth_rejected(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            parent = await fixture.create(unique_name("gh-d2003-parent"))
            assert parent.status_code == 201, parent.text
            parent_id = parent.json()["data"]["group_id"]
            name = unique_name("gh-d2003-same")
            first = await fixture.create(name, parent=parent_id)
            assert first.status_code == 201, first.text
            duplicate = await fixture.create(name, parent=parent_id)
            assert duplicate.status_code == 400, duplicate.text
            assert "already exists under this parent" in duplicate.json()["detail"]

            # Build a five-level chain, then a sixth level must be rejected.
            chain_parent = parent_id
            for level in range(2, 6):
                created = await fixture.create(unique_name(f"gh-d2003-l{level}"), parent=chain_parent)
                assert created.status_code == 201, created.text
                chain_parent = created.json()["data"]["group_id"]
            sixth = await fixture.create(unique_name("gh-d2003-l6"), parent=chain_parent)
            assert sixth.status_code == 400, sixth.text
            assert "cannot exceed 5 levels" in sixth.json()["detail"]
            write_case_evidence(CASE_ID, {"sibling_duplicate": 400, "sixth_level": 400})
        finally:
            await fixture.cleanup()


async def test_create_cross_tenant_parent_rejected(tenant_a_admin, tenant_b_admin):
    async with admin_client(tenant_b_admin.access_token) as b_api:
        b_fixture = GroupFixture(b_api, tenant_b_admin.tenant_id)
        try:
            b_parent = await b_fixture.create(unique_name("gh-d2003-bparent"))
            assert b_parent.status_code == 201, b_parent.text
            b_parent_id = b_parent.json()["data"]["group_id"]
            async with admin_client(tenant_a_admin.access_token) as a_api:
                a_fixture = GroupFixture(a_api, tenant_a_admin.tenant_id)
                try:
                    cross = await a_fixture.create(unique_name("gh-d2003-cross"), parent=b_parent_id)
                    assert cross.status_code == 400, cross.text
                    assert "does not belong to tenant" in cross.json()["detail"]
                    write_case_evidence(CASE_ID, {"cross_tenant_parent": 400})
                finally:
                    await a_fixture.cleanup()
        finally:
            await b_fixture.cleanup()