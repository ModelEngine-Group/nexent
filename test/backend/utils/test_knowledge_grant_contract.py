# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest
from pydantic import ValidationError

from contracts.knowledge.scope import KnowledgeBaseGrantRequest
from contracts.access.resource_grant import GroupGrantRequest, ResourceGrantRequest


@pytest.mark.parametrize("contract", [KnowledgeBaseGrantRequest, ResourceGrantRequest])
def test_tenant_view_request_is_exclusive(contract):
    payload = {"scope": "all", "items": []}
    assert contract.model_validate(payload).model_dump() == payload
    with pytest.raises(ValidationError):
        contract.model_validate({**payload, "items": [{"group_id": 1, "action": "edit"}]})
    with pytest.raises(ValidationError):
        contract.model_validate({**payload, "action": "edit"})
    with pytest.raises(ValidationError):
        GroupGrantRequest.model_validate(payload)


@pytest.mark.parametrize(
    "items",
    [
        [],
        [{"group_id": 3, "action": "edit"}, {"group_id": 5, "action": "view"}],
        [{"group_id": 3, "action": "unknown_action"}],
    ],
)
def test_accepts_group_payload_for_grant_service(items):
    payload = {"scope": "groups", "items": items}

    assert KnowledgeBaseGrantRequest.model_validate(payload).model_dump() == payload


@pytest.mark.parametrize("group_id", [0, -1, True, "3", 3.5, None])
def test_requires_positive_integer_group_id(group_id):
    with pytest.raises(ValidationError) as exc:
        KnowledgeBaseGrantRequest.model_validate(
            {"scope": "groups", "items": [{"group_id": group_id, "action": "view"}]}
        )

    assert exc.value.errors()[0]["loc"] == ("items", 0, "group_id")


@pytest.mark.parametrize(
    "payload,location",
    [
        ({"scope": "unknown", "items": []}, ("scope",)),
        ({"items": []}, ("scope",)),
        ({"scope": "groups"}, ("items",)),
        ({"scope": "groups", "items": None}, ("items",)),
        ({"scope": "groups", "items": [], "tenant_id": "other"}, ("tenant_id",)),
        ({"scope": "groups", "items": [{"group_id": 3, "action": ""}]}, ("items", 0, "action")),
    ],
)
def test_rejects_invalid_grant_shape(payload, location):
    with pytest.raises(ValidationError) as exc:
        KnowledgeBaseGrantRequest.model_validate(payload)

    assert exc.value.errors()[0]["loc"] == location


def test_rejects_duplicate_group_entries():
    with pytest.raises(ValidationError) as exc:
        KnowledgeBaseGrantRequest.model_validate(
            {
                "scope": "groups",
                "items": [{"group_id": 3, "action": "view"}, {"group_id": 3, "action": "edit"}],
            }
        )

    assert exc.value.errors()[0]["loc"] == ("items",)
    assert "group_id must be unique" in exc.value.errors()[0]["msg"]
