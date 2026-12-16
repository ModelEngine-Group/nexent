# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Validate shared Tool constructor parameters independently of service ownership."""

import json
from math import isfinite
from typing import Any, Dict
from urllib.parse import urlsplit

from contracts.constants.constants import TOOL_PARAM_CONSTRAINT_KEYS, TOOL_PARAM_CONSTRAINT_RULES
from contracts.errors.exceptions import ValidationError
from contracts.errors.messages import ErrorMessage
from infrastructure.knowledge_tool_parameters import knowledge_tool_name, storage_knowledge_params

TOOL_PARAM_CONSTRAINT_ERROR_MESSAGES = ErrorMessage.get_param_constraint_messages()


def _coerce_param_value(
    tool_name: str,
    param_name: str,
    value_type: str,
    raw_value: Any,
    constraint_key: str,
):
    """
    Coerce the initial value and validate its data type.

    When the constraint key contains "length", the string length is returned.
    Otherwise the value is converted to the type expected by the parameter.

    Args:
        tool_name: Tool name
        param_name: Parameter name
        value_type: Expected parameter type
        raw_value: Raw value to coerce
        constraint_key: Constraint key being validated

    Returns:
        The coerced value (string length, string, or numeric value)

    Raises:
        ValidationError: If the value cannot be coerced to the expected type
    """
    if "length" in constraint_key:
        return len(str(raw_value))
    elif value_type == "string":
        return str(raw_value)

    try:
        numeric_value = float(raw_value)
    except (TypeError, ValueError):
        raise ValidationError(
            TOOL_PARAM_CONSTRAINT_ERROR_MESSAGES["valid_type"].format(
                tool_name=tool_name, param_name=param_name, value_type=value_type
            )
        )
    if value_type == "integer" and not numeric_value.is_integer():
        raise ValidationError(
            TOOL_PARAM_CONSTRAINT_ERROR_MESSAGES["integer"].format(
                tool_name=tool_name, param_name=param_name
            )
        )
    return numeric_value


def _format_constraint_message(
    key: str, tool_name: str, param_name: str, value: Any
) -> str:
    """Format a tool parameter constraint message from its centralized template."""
    return TOOL_PARAM_CONSTRAINT_ERROR_MESSAGES[key].format(
        tool_name=tool_name, param_name=param_name, value=value
    )


def _apply_param_constraints(
    tool_name: str,
    param_name: str,
    value_type: str,
    raw_value: Any,
    constraints: Dict[str, Any],
):
    """
    Apply a parameter's DB-stored constraints to a single configured value.

    Args:
        tool_name: Tool name
        param_name: Parameter name
        value_type: Expected parameter type
        raw_value: Raw value to validate
        constraints: Constraint definitions to apply
    """
    if any(key in constraints for key in TOOL_PARAM_CONSTRAINT_KEYS):
        for key, check_fn in TOOL_PARAM_CONSTRAINT_RULES:
            if key not in constraints:
                continue
            value = _coerce_param_value(
                tool_name, param_name, value_type, raw_value, key
            )
            if check_fn(value, constraints[key]):
                raise ValidationError(
                    _format_constraint_message(
                        key, tool_name, param_name, constraints[key]
                    )
                )


def _sensitive(name):
    key = "".join(character for character in name.lower() if character.isalnum())
    return any(marker in key for marker in ("apikey", "password", "token", "secret", "authorization", "credential"))


def _specs(tool):
    return {spec["name"]: spec for spec in tool.get("params") or [] if spec.get("name")}


def _empty(value):
    return value is None or value == [] or (isinstance(value, str) and not value.strip())


def _valid_type(kind, value):
    if kind == "integer":
        return type(value) is int
    if kind in ("number", "float"):
        return type(value) in (int, float) and isfinite(value)
    expected = {"string": str, "boolean": bool, "array": list, "object": dict}.get(kind)
    return expected is None or isinstance(value, expected)


def normalize_tool_value(tool, name, spec, value):
    """Validate and normalize one constructor value using its catalog declaration."""
    if name == "dataset_ids" and tool["name"] in {"dify_search", "idata_search"} and not _empty(value):
        try:
            ids = json.loads(value) if isinstance(value, str) else value
            if not isinstance(ids, list) or not ids or not all(isinstance(item, str) and item.strip() for item in ids):
                raise ValueError
        except ValueError:
            raise ValidationError("dataset_ids must be a non-empty array of IDs") from None
        value = json.dumps(ids)
    if _empty(value):
        if not spec.get("optional", True):
            raise ValidationError(f"Missing required Tool configuration field: {name}")
        return value
    if isinstance(value, str) and spec.get("type") in ("array", "object"):
        try:
            value = json.loads(value)
        except ValueError:
            raise ValidationError(f"Invalid Tool configuration field: {name}") from None
    if not _valid_type(spec.get("type"), value):
        raise ValidationError(f"Invalid Tool configuration field: {name}")
    if spec.get("enum") and value not in spec["enum"]:
        raise ValidationError(f"Invalid Tool configuration field: {name}")
    if spec.get("constraints"):
        _apply_param_constraints(tool["name"], name, spec.get("type") or "", value, spec["constraints"])
    return value


def shared_tool_storage_params(tool, values):
    """Accept public knowledge scope keys before validating the native Tool schema."""
    name = knowledge_tool_name(tool.get("name"), tool.get("class_name"))
    try:
        return storage_knowledge_params(name, values or {})
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


def merge_shared_values(tool, previous, changes):
    """Apply submitted fields and validate the resulting constructor options."""
    previous = shared_tool_storage_params(tool, previous)
    changes = shared_tool_storage_params(tool, changes)
    specs = _specs(tool)
    if changes.keys() - specs.keys():
        raise ValidationError("Unknown Tool configuration field")
    result = {name: value for name, value in (previous or {}).items() if name in specs}
    for name, value in changes.items():
        if value is None:
            result.pop(name, None)
        elif not (_sensitive(name) and value == "********"):
            result[name] = value
    for name, spec in specs.items():
        value = normalize_tool_value(tool, name, spec, result.get(name, spec.get("default")))
        if name in result:
            result[name] = value
    return result


def _public_values(tool, params):
    values, configured = {}, []
    for name, spec in _specs(tool).items():
        value = (params or {}).get(name, spec.get("default"))
        secret_url = False
        if name.endswith("url") and isinstance(value, str):
            try:
                url = urlsplit(value)
                secret_url = bool(url.username or url.password or url.query or url.fragment)
            except ValueError:
                secret_url = True
        if _sensitive(name) or secret_url:
            if not _empty(value):
                configured.append(name)
        elif value is not None:
            values[name] = value
    return values, configured


def _usable_value(tool, name, spec, value):
    if _empty(value) or (_sensitive(name) and value == "********"):
        return None
    try:
        return normalize_tool_value(tool, name, spec, value)
    except ValidationError:
        return None


def choose_tool_values(tool, explicit, legacy):
    """Select legal values and return field-only conflict and error details."""
    explicit = shared_tool_storage_params(tool, explicit) if explicit is not None else None
    legacy = shared_tool_storage_params(tool, legacy)
    values, conflicts, unresolved = {}, [], []
    for name, spec in sorted(_specs(tool).items()):
        default = _usable_value(tool, name, spec, spec.get("default"))
        legacy_value = _usable_value(tool, name, spec, legacy.get(name))
        if explicit is None:
            preferred = None
            override = legacy_value
        else:
            explicit_value = _usable_value(tool, name, spec, explicit.get(name))
            preferred = explicit_value if explicit_value is not None else default
            override = explicit_value if preferred is not None else legacy_value
        if preferred is not None and legacy_value is not None and preferred != legacy_value:
            conflicts.append(name)
        if override is not None:
            values[name] = override
        elif default is None and (not spec.get("optional", True) or not _empty(legacy.get(name))
                                  or not _empty((explicit or {}).get(name)) or not _empty(spec.get("default"))):
            unresolved.append(name)
    return values, conflicts, unresolved
