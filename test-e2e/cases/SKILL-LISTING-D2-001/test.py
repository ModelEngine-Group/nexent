# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify that Skill listing snapshots follow the repository lifecycle."""

import pytest

from shared.factories.skill import _create_skill, _delete_skill
from shared.http import assert_status, client
from shared.repository_reviews import approve_listing, pending_review, withdraw_submission


async def _listings(api, skill_id, **filters):
    response = await api.get("/repository/skill", params={"skill_id": skill_id, **filters})
    assert_status(response, 200)
    return response.json()["items"]


async def _transition(api, listing_id, status):
    result = await api.patch(f"/repository/skill/{listing_id}/status", json={"status": status})
    assert_status(result, 200)
    assert result.json()["status"] == status


@pytest.mark.stage("D2")
@pytest.mark.case_id("SKILL-LISTING-D2-001")
@pytest.mark.asyncio
@pytest.mark.parametrize("first_transition", ["withdraw", "take_down"])
async def test_skill_listing_reuse_and_retirement(tenant_a_admin, first_transition):
    skill = await _create_skill(tenant_a_admin, "listing-lifecycle")
    name, skill_id = skill["name"], int(skill["skill_id"])
    async with client("config", token=tenant_a_admin.access_token) as api:
        source_deleted = False
        try:
            submitted = await api.post(f"/repository/skill/{skill_id}", json={"content": "first submission"})
            assert_status(submitted, 200)
            first = submitted.json()
            listing_id = None
            if first_transition == "take_down":
                listing_id = await approve_listing(api, first, "skill", skill_id)
                await _transition(api, listing_id, "not_shared")
            else:
                await withdraw_submission(api, first, "skill", skill_id)
            assert await _listings(api, skill_id, status="shared") == []

            description = "updated source skill description"
            edited = await api.put(f"/skills/{skill_id}", json={"description": description})
            assert_status(edited, 200)
            resubmitted = await api.post(f"/repository/skill/{skill_id}", json={"content": "updated submission"})
            assert_status(resubmitted, 200)
            second = resubmitted.json()
            assert second["review_id"] != first["review_id"]
            assert second["submit_description"] == "updated submission"
            assert second["description"] == description
            published_id = await approve_listing(api, second, "skill", skill_id)
            if listing_id is not None:
                assert published_id == listing_id
            listing_id = published_id
            visible = await _listings(api, skill_id, status="shared")
            assert [item["skill_repository_id"] for item in visible] == [listing_id]
            assert visible[0]["description"] == description

            if first_transition == "withdraw":
                await _transition(api, listing_id, "not_shared")
            await _delete_skill(tenant_a_admin, name)
            source_deleted = True
            if first_transition == "take_down":
                published = await api.get(f"/repository/skill/{listing_id}")
                assert_status(published, 200)
                assert published.json()["status"] == "shared"
                await _transition(api, listing_id, "not_shared")
            retired = await api.get(f"/repository/skill/{listing_id}")
            assert_status(retired, 404)
            assert await _listings(api, skill_id) == []
        finally:
            try:
                for item in await _listings(api, skill_id):
                    if item["status"] != "not_shared":
                        await _transition(api, item["skill_repository_id"], "not_shared")
            finally:
                if not source_deleted:
                    await _delete_skill(tenant_a_admin, name)


@pytest.mark.stage("D2")
@pytest.mark.case_id("SKILL-LISTING-D2-001")
@pytest.mark.asyncio
async def test_deleted_pending_skill_cannot_be_approved(tenant_a_admin):
    skill = await _create_skill(tenant_a_admin, "listing-deleted-pending")
    name, skill_id = skill["name"], int(skill["skill_id"])
    source_deleted = False
    async with client("config", token=tenant_a_admin.access_token) as api:
        try:
            submitted = await api.post(f"/repository/skill/{skill_id}")
            assert_status(submitted, 200)
            review_id = await pending_review(api, submitted.json(), "skill", skill_id)
            assert await _listings(api, skill_id, status="pending_review") == []
            await _delete_skill(tenant_a_admin, name)
            source_deleted = True
            approval = await api.post(f"/reviews/{review_id}/decision", json={"decision": "approve"})
            assert_status(approval, 409)
            assert "SOURCE_UNAVAILABLE" in approval.text
            shared = await _listings(api, skill_id, status="shared")
            assert shared == []
        finally:
            try:
                for item in await _listings(api, skill_id):
                    if item["status"] in ("pending_review", "shared"):
                        await _transition(api, item["skill_repository_id"], "not_shared")
            finally:
                if not source_deleted:
                    await _delete_skill(tenant_a_admin, name)
