# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resource grant options and access resolution."""

from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum


class ResourceType(StrEnum):
    KB = "kb"
    AIDP_KB = "aidp_kb"
    AGENT = "agent"
    MCP = "mcp"
    SKILL = "skill"
    MODEL = "model"


class GrantScope(StrEnum):
    GROUPS = "groups"
    ALL = "all"


class GrantAction(StrEnum):
    VIEW = "view"
    EDIT = "edit"
    USE = "use"


@dataclass(frozen=True)
class ScopeOption:
    code: GrantScope
    name_zh: str
    name_en: str


@dataclass(frozen=True)
class ActionOption:
    code: GrantAction
    name_zh: str
    name_en: str
    description_zh: str


@dataclass(frozen=True)
class GrantConfig:
    resource_type: ResourceType
    scopes: tuple[ScopeOption, ...]
    actions: tuple[ActionOption, ...]
    default_scope: GrantScope
    default_action: GrantAction


@dataclass(frozen=True)
class GrantRecord:
    scope: GrantScope
    action: GrantAction
    group_id: int | None = None


_GROUPS = ScopeOption(GrantScope.GROUPS, "指定的用户组", "Selected groups")
_TENANT = ScopeOption(GrantScope.ALL, "租户内公开", "Everyone in this tenant")
_VIEW = ActionOption(GrantAction.VIEW, "可查看", "View", "用户组里的人能查看和使用这个资源")
_EDIT = ActionOption(GrantAction.EDIT, "可编辑", "Edit", "用户组里的人能修改这个资源")
_USE = ActionOption(GrantAction.USE, "可使用", "Can use", "被授权的人可以使用这个模型")


def get_grant_config(resource_type: ResourceType) -> GrantConfig:
    """Return form options. Group defaults alone do not grant any access."""
    if resource_type == ResourceType.MODEL:
        return GrantConfig(resource_type, (_TENANT, _GROUPS), (_USE,), GrantScope.ALL, GrantAction.USE)
    scopes = (_GROUPS,) if resource_type == ResourceType.AIDP_KB else (_GROUPS, _TENANT)
    return GrantConfig(resource_type, scopes, (_VIEW, _EDIT), GrantScope.GROUPS, GrantAction.VIEW)


def resolve_access(
    *,
    user_id: str,
    created_by: str | None,
    has_full_scope: bool,
    group_ids: Collection[int],
    records: Collection[GrantRecord],
) -> GrantAction | None:
    """Resolve access using records for one resource and direct groups in the same tenant."""
    if user_id == created_by or has_full_scope:
        return GrantAction.EDIT

    for record in records:
        if record.scope == GrantScope.ALL:
            return record.action

    matched_actions = {
        record.action
        for record in records
        if record.scope == GrantScope.GROUPS and record.group_id in group_ids
    }
    for action in (GrantAction.EDIT, GrantAction.VIEW, GrantAction.USE):
        if action in matched_actions:
            return action
    return None
