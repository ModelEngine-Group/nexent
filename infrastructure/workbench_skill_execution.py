# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared Workbench Skill access and configuration policy."""

from collections.abc import Collection, Mapping
from copy import deepcopy
from math import isfinite

from contracts.errors.exceptions import WorkbenchError


def select_workbench_skill_ids(names: Mapping[int, str], explicit_ids: Collection[int]) -> list[int]:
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


def resolve_skill_config(schemas, defaults, published, runtime):
    """Validate declared configuration after applying the three precedence layers."""
    fields = {item["name"]: item for item in schemas if isinstance(item, dict) and item.get("name")}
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
