# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest

from permission.authorization.grants import (
    GrantAction,
    GrantRecord,
    GrantScope,
    ResourceType,
    get_grant_config,
    resolve_access,
)


@pytest.mark.parametrize("resource_type", list(ResourceType))
def test_resource_declares_its_grant_options(resource_type):
    config = get_grant_config(resource_type)

    assert config.resource_type == resource_type
    if resource_type == ResourceType.MODEL:
        assert [scope.code for scope in config.scopes] == ["all", "groups"]
        assert [action.code for action in config.actions] == ["use"]
        assert (config.default_scope, config.default_action) == ("all", "use")
    else:
        assert [scope.code for scope in config.scopes] == (["groups"] if resource_type == ResourceType.AIDP_KB else ["groups", "all"])
        assert [action.code for action in config.actions] == ["view", "edit"]
        assert (config.default_scope, config.default_action) == ("groups", "view")
    for scope in config.scopes:
        if scope.code == GrantScope.ALL:
            assert (scope.name_zh, scope.name_en) == ("租户内公开", "Everyone in this tenant")
    for action in config.actions:
        assert action.name_zh and action.name_en and action.description_zh


@pytest.mark.parametrize("created_by,full_scope", [("member", False), ("owner", True)])
def test_owner_and_full_scope_precede_everyone_grant(created_by, full_scope):
    result = resolve_access(
        user_id="member",
        created_by=created_by,
        has_full_scope=full_scope,
        group_ids=set(),
        records=[GrantRecord(GrantScope.ALL, GrantAction.USE)],
    )

    assert result == GrantAction.EDIT


@pytest.mark.parametrize(
    "groups,records,expected",
    [
        ({1, 2}, [(1, GrantAction.VIEW), (2, GrantAction.EDIT)], GrantAction.EDIT),
        ({1, 2}, [(2, GrantAction.EDIT), (1, GrantAction.VIEW)], GrantAction.EDIT),
        ({1}, [(1, GrantAction.VIEW), (2, GrantAction.EDIT)], GrantAction.VIEW),
        ({1}, [(1, GrantAction.USE)], GrantAction.USE),
        ({2}, [(1, GrantAction.VIEW)], None),
        (set(), [(1, GrantAction.EDIT)], None),
        ({1}, [], None),
    ],
)
def test_resolve_direct_group_access(groups, records, expected):
    result = resolve_access(
        user_id="member",
        created_by="owner",
        has_full_scope=False,
        group_ids=groups,
        records=[GrantRecord(GrantScope.GROUPS, action, group_id) for group_id, action in records],
    )

    assert result == expected


@pytest.mark.parametrize("action", [GrantAction.USE, GrantAction.EDIT, GrantAction.VIEW])
def test_everyone_grant_precedes_direct_group_grant(action):
    result = resolve_access(
        user_id="member",
        created_by=None,
        has_full_scope=False,
        group_ids={1},
        records=[GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 1), GrantRecord(GrantScope.ALL, action)],
    )

    assert result == action
