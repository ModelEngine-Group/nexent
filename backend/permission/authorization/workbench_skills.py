# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared Workbench Skill access and configuration policy."""

from typing import Any, Dict
from collections.abc import Collection, Mapping
from copy import deepcopy
from math import isfinite

from contracts.constants.constants import CAN_EDIT_ALL_USER_ROLES, PERMISSION_EDIT, PERMISSION_PRIVATE, PERMISSION_READ
from contracts.errors.exceptions import ValidationError, WorkbenchError
from contracts.access.roles import has_any_role
from infrastructure.knowledge_tool_parameters import skill_knowledge_params
from infrastructure.official_email_skill import EMAIL_OPERATIONS, email_binding_changes, validate_email_tool_parameters
from infrastructure.official_skill_packages import OFFICIAL_SINGLE_TOOL_PACKAGES
from infrastructure.shared_tool_configuration import merge_shared_values, shared_tool_storage_params
from tools.skill.execution import merge_skill_tool_parameters
from permission.authorization.rbac import has_permission


def _to_group_id_set(group_ids: Any) -> set[int]:
    if isinstance(group_ids, str):
        return {
            int(group_id.strip())
            for group_id in group_ids.split(",")
            if group_id.strip().isdigit()
        }
    if isinstance(group_ids, list):
        return {
            int(group_id) for group_id in group_ids if str(group_id).strip().isdigit()
        }
    return set()


def can_view_skill(
    *,
    skill: Dict[str, Any],
    user_id: str,
    user_role: str,
    user_group_ids: set[int],
) -> bool:
    """Return whether a skill is available to the current user."""
    if skill.get("source") == "official":
        return True
    if has_permission(user_role, "skill:full_scope"):
        return True
    if str(skill.get("created_by")) == str(user_id):
        return True
    if skill.get("ingroup_permission") == PERMISSION_PRIVATE:
        return False
    return bool(user_group_ids.intersection(_to_group_id_set(skill.get("group_ids"))))


def resolve_skill_permission(
    *,
    skill: Dict[str, Any],
    user_id: str,
    user_role: str,
    user_group_ids: set[int],
) -> str:
    """Resolve whether the current user can edit or only use a visible skill."""
    if has_permission(user_role, "skill:full_scope"):
        return PERMISSION_EDIT
    if str(skill.get("created_by")) == str(user_id):
        return PERMISSION_EDIT
    if skill.get("ingroup_permission") != PERMISSION_EDIT:
        return PERMISSION_READ
    return (
        PERMISSION_EDIT
        if user_group_ids.intersection(_to_group_id_set(skill.get("group_ids")))
        else PERMISSION_READ
    )


def select_workbench_skill_ids(
    names: Mapping[int, str], explicit_ids: Collection[int],
) -> list[int]:
    """Choose a complete skill per name before resolving configs, tools or files."""
    selected: dict[str, int] = {}
    for skill_id, name in names.items():
        previous = selected.get(name)
        if previous is not None:
            previous_is_explicit = previous in explicit_ids
            current_is_explicit = skill_id in explicit_ids
            if previous_is_explicit == current_is_explicit:
                raise WorkbenchError("RUNTIME_SKILL_NAME_CONFLICT")
            if previous_is_explicit:
                continue
        selected[name] = skill_id
    return list(selected.values())


def resolve_skill_config(schemas, defaults, published, runtime, *, skill_name=None):
    """Validate declared configuration after applying the three precedence layers."""
    fields = {item["name"]: item for item in schemas if isinstance(item, dict) and item.get("name")}
    try:
        defaults, published, runtime = (
            skill_knowledge_params(skill_name, values, fields)
            for values in (defaults, published, runtime)
        )
    except ValueError as exc:
        raise WorkbenchError("RUNTIME_SKILL_CONFIG_INVALID") from exc
    values = deepcopy(defaults)
    values.update(deepcopy(published))
    values.update(deepcopy(runtime))
    if any(name not in fields for name in runtime):
        raise WorkbenchError("RUNTIME_SKILL_CONFIG_INVALID")
    types = {
        "string": str, "boolean": bool, "integer": int,
        "number": (int, float), "object": dict, "array": list,
    }
    for name, schema in fields.items():
        value = values.get(name)
        if value is None and "default" in schema:
            value = values[name] = deepcopy(schema["default"])
        if value is None or value == "":
            if schema.get("required"):
                raise WorkbenchError("RUNTIME_SKILL_CONFIG_INVALID")
            continue
        expected = types.get(schema.get("type"))
        if expected and (not isinstance(value, expected) or (
            schema.get("type") in {"integer", "number"} and isinstance(value, bool)
        )):
            raise WorkbenchError("RUNTIME_SKILL_CONFIG_INVALID")
        if isinstance(schema.get("enum"), list) and value not in schema["enum"]:
            raise WorkbenchError("RUNTIME_SKILL_CONFIG_INVALID")
        if schema.get("type") in {"integer", "number"}:
            if not isfinite(value):
                raise WorkbenchError("RUNTIME_SKILL_CONFIG_INVALID")
            if schema.get("minimum") is not None and value < schema["minimum"]:
                raise WorkbenchError("RUNTIME_SKILL_CONFIG_INVALID")
            if schema.get("maximum") is not None and value > schema["maximum"]:
                raise WorkbenchError("RUNTIME_SKILL_CONFIG_INVALID")
    return values


def trusted_official_skill(source, name):
    return source == "official" and name in OFFICIAL_SINGLE_TOOL_PACKAGES


def workbench_shared_tool(trusted, tool_ids, mounted, requires_binding):
    """Separate a trusted official mount's constructor inputs from model-readable Skill state."""
    if not (mounted is not None or requires_binding):
        return None
    if not trusted and not requires_binding:
        return None
    if not trusted or len(tool_ids) != 1:
        raise WorkbenchError("RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE")
    return {"tool_id": tool_ids[0], "overrides": deepcopy(mounted or {}), "requires_binding": requires_binding}


def workbench_email_mount(definitions, mounted, selected_ids, requires_binding):
    """Resolve the effective mail operations without copying credentials into Skill config."""
    tools = [tool for tool in definitions if tool.get("name") in EMAIL_OPERATIONS]
    if len({tool["name"] for tool in tools}) != len(tools):
        raise WorkbenchError("RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE")
    if requires_binding and (not selected_ids or not set(selected_ids).issubset({t["tool_id"] for t in tools})):
        raise WorkbenchError("RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE")
    try:
        patches = email_binding_changes(tools, selected_ids or (), mounted or {})
    except ValidationError as exc:
        raise WorkbenchError("RUNTIME_SKILL_CONFIG_INVALID") from exc
    return {
        "operations": {str(tool_id): patch for tool_id, patch in patches.items()},
        "requires_binding": requires_binding,
    }


def mount_overrides(shared, tool_id):
    if "operations" in shared:
        return shared["operations"][str(tool_id)]
    return shared["overrides"]


def workbench_tool_params(definition, instance_params, shared_skills):
    """Apply compatible temporary fields to one authorized Tool instance or its catalog defaults."""
    tool_id = definition["tool_id"]
    if definition.get("source") != "local" or definition.get("is_available") is not True:
        raise ValidationError("Official Workbench Skill requires an available Local Tool")
    if instance_params is None and any(skill["shared_tool"]["requires_binding"] for skill in shared_skills):
        raise ValidationError("Official Skill requires an enabled shared Tool binding")
    changes = merge_skill_tool_parameters(tool_id, [
        (skill["name"], shared_tool_storage_params(definition, mount_overrides(skill["shared_tool"], tool_id)))
        for skill in shared_skills
    ])
    values = merge_shared_values(definition, instance_params, changes)
    if any("operations" in skill["shared_tool"] for skill in shared_skills):
        validate_email_tool_parameters(definition, values)
    return values, changes


def validate_workbench_overrides(record: dict, supplied: dict | None) -> None:
    """Reject contradictory values provided by two temporary configuration sources."""
    if not record.get("workbench_temporary_fields") or not supplied:
        return
    supplied = shared_tool_storage_params(record, supplied)
    if any(
        name in supplied and (supplied[name] != value or type(supplied[name]) is not type(value))
        for name, value in (record.get("workbench_temporary_fields") or {}).items()
    ):
        raise ValidationError(f"Conflicting Workbench overrides for tool '{record.get('name')}'")
