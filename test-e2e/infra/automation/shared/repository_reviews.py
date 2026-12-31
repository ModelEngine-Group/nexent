# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Keep submission identities distinct from published repository identities."""

from shared.http import assert_status


async def pending_review(api, submission, kind, source_id):
    assert submission["resource_type"] == kind
    assert submission["source_resource_id"] == str(source_id)
    assert submission["status"] == "pending_review"
    review_id = submission["review_id"]
    detail = await api.get(f"/reviews/{review_id}")
    assert_status(detail, 200)
    current = detail.json()
    for key in ("review_id", "resource_type", "source_resource_id", "status", "repository_id"):
        assert current[key] == submission[key], key
    return review_id


async def approve_listing(api, submission, kind, source_id):
    review_id = await pending_review(api, submission, kind, source_id)
    response = await api.post(f"/reviews/{review_id}/decision", json={"decision": "approve"})
    assert_status(response, 200)
    result = response.json()
    assert result["review_id"] == review_id
    assert result["status"] == "approved"
    assert result["source_resource_id"] == str(source_id)
    assert result["resource_type"] == kind
    return int(result["repository_id"])


async def withdraw_submission(api, submission, kind, source_id):
    review_id = await pending_review(api, submission, kind, source_id)
    result = await api.post(f"/reviews/{review_id}/decision", json={"decision": "withdraw"})
    assert_status(result, 200)
    assert result.json()["withdrawn"] is True
    assert result.json()["review_id"] == review_id
    assert_status(await api.get(f"/reviews/{review_id}"), 404)
