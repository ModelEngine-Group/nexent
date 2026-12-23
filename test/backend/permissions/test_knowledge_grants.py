# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from permission.authorization import dac
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope


@pytest.mark.parametrize(
    "role,user_id,groups,grants,tenant,features,expected",
    [
        ("USER", "owner", [], [], "a", {"kb:read", "kb:update"}, "CREATOR"),
        ("ADMIN", "someone", [], [], "a", {"kb:read", "kb:update"}, None),
        ("ADMIN", "someone", [], [GrantAction.VIEW], "a", {"kb:read", "kb:update"}, "EDIT"),
        ("USER", "member", [7], [GrantAction.EDIT], "a", {"kb:read", "kb:update"}, "EDIT"),
        ("USER", "member", [7], [GrantAction.EDIT], "a", {"kb:read"}, "READ_ONLY"),
        ("USER", "member", [7], [GrantAction.EDIT], "a", {"kb:update"}, None),
        ("USER", "member", [7], [GrantAction.VIEW], "a", {"kb:read", "kb:update"}, "READ_ONLY"),
        ("USER", "outsider", [8], [GrantAction.VIEW], "a", {"kb:read"}, None),
        ("USER", "member", [7], [GrantAction.EDIT], "b", {"kb:read", "kb:update"}, None),
    ],
)
def test_knowledge_grant_and_functional_permission_intersect(
    monkeypatch, role, user_id, groups, grants, tenant, features, expected,
):
    monkeypatch.setattr(dac, "get_role_permissions", lambda _: features)
    record = {
        "index_name": "handbook", "tenant_id": "a", "created_by": "owner",
        "ingroup_permission": "EDIT", "group_ids": "8",
        "knowledge_grants": [GrantRecord(GrantScope.GROUPS, action, 7) for action in grants],
    }

    actual = dac.resolve_knowledge_permissions(
        [record], user_id, tenant, {"tenant_id": tenant, "user_roles": [role]}, groups, speed_mode=False,
    )

    assert actual == {"handbook": expected}


def test_preserves_read_only_special_knowledge_bases(monkeypatch):
    monkeypatch.setattr(dac, "get_role_permissions", lambda _: {"kb:read", "kb:update"})
    records = [
        {"index_name": "asset", "tenant_id": ASSET_OWNER_TENANT_ID, "created_by": "admin"},
        {"index_name": "data", "tenant_id": "a", "knowledge_sources": "datamate", "created_by": "admin"},
    ]

    assert dac.resolve_knowledge_permissions(
        records, "admin", "a", {"tenant_id": "a", "user_roles": ["ADMIN"]}, [], speed_mode=False,
    ) == {"asset": "READ_ONLY", "data": "READ_ONLY"}


def test_delete_and_edit_require_their_own_function_permissions(monkeypatch):
    monkeypatch.setattr(dac, "get_role_permissions", lambda _: {"kb:read", "kb:delete"})
    records = [{
        "index_name": "handbook", "tenant_id": "a", "created_by": "owner",
        "knowledge_grants": [GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 7)],
    }]
    membership = {"tenant_id": "a", "user_roles": ["USER"]}

    assert dac.resolve_knowledge_permissions(
        records, "member", "a", membership, [7], speed_mode=False,
    ) == {"handbook": "READ_ONLY"}
    assert dac.resolve_knowledge_permissions(
        records, "member", "a", membership, [7], speed_mode=False, write_permission="kb:delete",
    ) == {"handbook": "EDIT"}
