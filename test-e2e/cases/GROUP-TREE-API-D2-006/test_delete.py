# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""GROUP-TREE-API-D2-006: DELETE /groups/{id} returns structured rejections and deletes empty groups."""

import pytest

from shared.case_evidence import write_case_evidence
from shared.group_hierarchy import GroupFixture, admin_client, unique_name

CASE_ID = "GROUP-TREE-API-D2-006"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D2")]


async def test_delete_children_rejected(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            parent = await fixture.create(unique_name("gh-d2006-parent"))
            assert parent.status_code == 201, parent.text
            parent_id = parent.json()["data"]["group_id"]
            child = await fixture.create(unique_name("gh-d2006-child"), parent=parent_id)
            assert child.status_code == 201, child.text
            rejected = await api.delete(f"/groups/{parent_id}")
            assert rejected.status_code == 400, rejected.text
            body = rejected.json()
            assert body["reason"] == "HAS_CHILDREN"
            assert body["message"] == "Delete or move child groups first"
            write_case_evidence(CASE_ID, {"has_children": body})
        finally:
            await fixture.cleanup()


async def test_delete_members_rejected(tenant_a_admin, tenant_a_user):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            created = await fixture.create(unique_name("gh-d2006-members"), user_ids=[tenant_a_user.user_id])
            assert created.status_code == 201, created.text
            group_id = created.json()["data"]["group_id"]
            rejected = await api.delete(f"/groups/{group_id}")
            assert rejected.status_code == 400, rejected.text
            body = rejected.json()
            assert body["reason"] == "HAS_MEMBERS"
            assert body["member_count"] == 1
            assert isinstance(body["member_names"], list) and 1 <= len(body["member_names"]) <= 5
            assert "Remove them first" in body["message"]
            write_case_evidence(CASE_ID, {"has_members": body})
        finally:
            await fixture.cleanup()


async def test_delete_empty_succeeds(tenant_a_admin):
    tenant = tenant_a_admin.tenant_id
    async with admin_client(tenant_a_admin.access_token) as api:
        fixture = GroupFixture(api, tenant)
        try:
            created = await fixture.create(unique_name("gh-d2006-empty"))
            assert created.status_code == 201, created.text
            group_id = created.json()["data"]["group_id"]
            deleted = await api.delete(f"/groups/{group_id}")
            assert deleted.status_code == 200, deleted.text
            assert deleted.json()["message"] == "Group deleted successfully"
            write_case_evidence(CASE_ID, {"empty_delete": 200, "group_id": group_id})
        finally:
            await fixture.cleanup()