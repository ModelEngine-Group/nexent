# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Permission catalog: menus, resource types and the points open to custom roles."""

from __future__ import annotations

from typing import Any

from .actions import ACTION_BY_CODE, ACTIONS, Action
from .points import PERMISSION_POINT_CODES, PERMISSION_POINTS, PermissionPoint, is_valid_permission
from .resources import (
    MENU_BY_KEY,
    MENUS,
    RESOURCE_TYPE_BY_KEY,
    RESOURCE_TYPES,
    PermissionMenu,
    PermissionResourceType,
)


__all__ = [
    "ACTIONS",
    "ACTION_BY_CODE",
    "MENUS",
    "MENU_BY_KEY",
    "PERMISSION_POINT_CODES",
    "PERMISSION_POINTS",
    "RESOURCE_TYPES",
    "RESOURCE_TYPE_BY_KEY",
    "Action",
    "PermissionMenu",
    "PermissionPoint",
    "PermissionResourceType",
    "is_valid_permission",
    "permission_catalog_payload",
]


def permission_catalog_payload(aidp_enabled: bool = True) -> dict[str, Any]:
    """Return the catalog grouped by menu and resource type.

    ``aidp_enabled`` follows the deployment switch: when AIDP knowledge bases
    are off, AIDP resources and ontology pages are omitted.
    """
    pages: list[dict[str, Any]] = []
    for menu in MENUS:
        resources = [
            resource
            for resource in RESOURCE_TYPES
            if resource.menu_key == menu.key and (aidp_enabled or not resource.aidp_only)
        ]
        if not resources:
            continue
        pages.append(
            {
                "key": menu.key,
                "name_zh": menu.name_zh,
                "name_en": menu.name_en,
                "route": menu.route,
                "fixed": menu.fixed,
                "resources": [
                    {
                        "key": resource.key,
                        "name_zh": resource.name_zh,
                        "name_en": resource.name_en,
                        "description_zh": resource.description_zh,
                        "description_en": resource.description_en,
                        "points": [
                            {
                                "code": point.code,
                                "name_zh": point.name_zh,
                                "name_en": point.name_en,
                                "description_zh": point.description_zh,
                                "description_en": point.description_en,
                                "requires": list(point.requires),
                            }
                            for point in PERMISSION_POINTS
                            if point.resource_key == resource.key
                        ],
                    }
                    for resource in resources
                ],
            }
        )
    return {
        "actions": [
            {"code": action.code, "name_zh": action.name_zh, "name_en": action.name_en}
            for action in ACTIONS
        ],
        "pages": pages,
    }
