# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from contracts.access.resource_grant import ModelGrantRequest
from permission.authorization import grant_storage, model_grants
from permission.authorization.grants import GrantAction, GrantScope, ResourceType


@pytest.mark.parametrize("grant, scope, items", [
    (None, GrantScope.ALL, ()),
    ({"scope": "groups", "items": []}, GrantScope.GROUPS, []),
    ({"scope": "groups", "items": [{"group_id": 1, "action": "use"}]}, GrantScope.GROUPS, [(1, "use")]),
])
def test_save_model_grant_writes_the_requested_scope(monkeypatch, grant, scope, items):
    replace = Mock()
    monkeypatch.setattr(model_grants.grant_storage, "replace", replace)
    session = Mock()

    model_grants.save_model_grant(session, tenant_id="tenant", model_id=4, actor_id="owner", grant=grant)

    replace.assert_called_once_with(
        session, tenant_id="tenant", resource_type=ResourceType.MODEL, resource_id="4",
        actor_id="owner", scope=scope, items=items,
    )


@pytest.mark.parametrize("scope, items", [
    ("groups", [{"group_id": 1, "action": "edit"}]),
    ("groups", [{"group_id": 1, "action": "use"}, {"group_id": 1, "action": "use"}]),
    ("all", [{"group_id": 1, "action": "use"}]),
])
def test_model_grant_rejects_invalid_payloads(scope, items):
    with pytest.raises(ValidationError):
        ModelGrantRequest(scope=scope, items=items)


@pytest.mark.parametrize("user_id, full_scope", [("owner", False), ("administrator", True)])
def test_owners_and_full_scope_users_receive_model_use(user_id, full_scope):
    session = Mock()
    assert grant_storage.access(
        session, tenant_id="tenant", resource_type=ResourceType.MODEL, resource_id="4",
        user_id=user_id, created_by="owner", has_full_scope=full_scope,
    ) == GrantAction.USE
    session.execute.assert_not_called()
