# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Validate the Local Tool declared by an official Skill archive."""

from contracts.constants.constants import SYSTEM_MANAGED_TOOL_NAMES
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from infrastructure.official_skill_packages import OFFICIAL_EMAIL_PACKAGE, declared_official_tools
from management.db.skill import repository


def invalid_official_skill_manifest(package_name: str) -> AppException:
    return AppException(
        ErrorCode.COMMON_VALIDATION_ERROR,
        "Official Skill archive must declare its package name and approved Local Tool dependencies",
        details={"skill_name": package_name, "reason": "invalid_official_skill_manifest"},
    )


def resolve_official_skill_tool(package_name: str, manifest: dict, tenant_id: str) -> list[int]:
    """Resolve the declared tool to one available Local Tool in the tenant."""
    tool_names = declared_official_tools(manifest, package_name)
    if not tool_names:
        raise invalid_official_skill_manifest(package_name)

    if package_name == OFFICIAL_EMAIL_PACKAGE:
        matches = [
            repository.find_available_local_tool_ids(name, tenant_id, available_only=False)
            for name in tool_names
        ]
        tool_ids = [ids[0] for ids in matches if len(ids) == 1]
        if tool_ids:
            return tool_ids
        raise AppException(
            ErrorCode.COMMON_VALIDATION_ERROR,
            "Official email Skill requires a uniquely registered email Tool in the tenant",
            details={"skill_name": package_name, "reason": "missing_local_tool"},
        )
    tool_name = tool_names[0]
    matches = (
        repository.find_available_local_tool_ids(tool_name, tenant_id)
        if tool_name not in SYSTEM_MANAGED_TOOL_NAMES
        else []
    )
    if len(matches) == 1:
        return matches

    raise AppException(
        ErrorCode.COMMON_VALIDATION_ERROR,
        "Official Skill dependency must resolve to exactly one available tenant Local Tool",
        details={
            "skill_name": package_name,
            "tool_name": tool_name,
            "reason": "ambiguous_local_tool" if matches else "missing_local_tool",
        },
    )
