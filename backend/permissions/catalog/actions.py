# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Actions a permission point can grant, in display order."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Action:
    code: str
    name_zh: str
    name_en: str


ACTIONS: tuple[Action, ...] = (
    Action(code="view", name_zh="查看", name_en="View"),
    Action(code="create", name_zh="新建", name_en="Create"),
    Action(code="edit", name_zh="编辑", name_en="Edit"),
    Action(code="delete", name_zh="删除", name_en="Delete"),
    Action(code="use", name_zh="使用", name_en="Use"),
    Action(code="audit", name_zh="审核", name_en="Review"),
    Action(code="full_scope", name_zh="全租户", name_en="Tenant-wide"),
)

ACTION_BY_CODE = {action.code: action for action in ACTIONS}
