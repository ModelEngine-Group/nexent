# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Project verified Creator bindings and runtime inputs without exposing configuration values."""

import ast
import json
import re
from typing import Any


def selection_values(value: Any) -> list[str]:
    """Read local arrays and legacy AIDP JSON/CSV ranges without losing IDs."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = value.split(",") if not value.strip().startswith("[") else []
    return (
        list(
            dict.fromkeys(
                str(item).strip()
                for item in value
                if isinstance(item, (str, int))
                and not isinstance(item, bool)
                and str(item).strip()
            )
        )
        if isinstance(value, list)
        else []
    )


def _collapse_whitespace(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _normalize_labels(value: Any) -> list[str]:
    """Return a safe list of display labels."""

    if not isinstance(value, list):
        return []
    return [str(label) for label in value if label is not None]


def _flatten_resource_text(value: Any, *, limit: int = 4000) -> list[str]:
    values: list[str] = []

    def visit(item: Any) -> None:
        if sum(len(value) for value in values) >= limit:
            return
        if isinstance(item, dict):
            for key, child in item.items():
                values.append(str(key))
                visit(child)
        elif isinstance(item, (list, tuple, set)):
            for child in item:
                visit(child)
        elif item is not None:
            values.append(str(item))

    visit(value)
    return values


def _normalize_input_strings(value: Any) -> Any:
    if isinstance(value, str):
        return _collapse_whitespace(value)
    if isinstance(value, dict):
        return {
            key: _normalize_input_strings(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_normalize_input_strings(item) for item in value]
    return value


def _parse_tool_inputs(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            try:
                parsed = ast.literal_eval(value)
            except (SyntaxError, ValueError):
                return {}
    else:
        return {}

    if not isinstance(parsed, dict):
        return {}
    return _normalize_input_strings(parsed)


def _normalize_frontend_param_type(value: Any) -> str:
    return {
        "integer": "number",
        "float": "number",
        "number": "number",
        "boolean": "boolean",
        "array": "array",
        "object": "object",
    }.get(str(value), "string")


def _normalize_tool_config(params: Any) -> list[dict[str, Any]]:
    if not isinstance(params, list):
        return []
    normalized: list[dict[str, Any]] = []
    for param in params:
        if not isinstance(param, dict) or not str(param.get("name") or "").strip():
            continue
        item = {
            "name": str(param["name"]),
            "type": _normalize_frontend_param_type(param.get("type")),
            "required": not bool(param.get("optional")),
            "value": param.get("default"),
            "description": str(param.get("description") or ""),
            "description_zh": str(param.get("description_zh") or ""),
        }
        if param.get("depends_on") is not None:
            item["depends_on"] = str(param["depends_on"])
        normalized.append(item)
    return normalized


def _normalize_skill_config(skill: dict[str, Any]) -> list[dict[str, Any]]:
    schemas = skill.get("config_schemas")
    defaults = skill.get("config_values")
    if not isinstance(schemas, list):
        return []
    default_values = defaults if isinstance(defaults, dict) else {}
    normalized: list[dict[str, Any]] = []
    for schema in schemas:
        if not isinstance(schema, dict) or not str(schema.get("name") or "").strip():
            continue
        item = dict(schema)
        item["name"] = str(schema["name"])
        item["type"] = _normalize_frontend_param_type(schema.get("type"))
        item["required"] = bool(
            schema.get("required", not bool(schema.get("optional")))
        )
        if item["name"] in default_values:
            item["value"] = default_values[item["name"]]
        elif "value" not in item and "default" in item:
            item["value"] = item["default"]
        item.pop("optional", None)
        item.pop("default", None)
        normalized.append(item)
    return normalized


def _bound_config_ready(resource: dict, values: Any) -> bool:
    values = values if isinstance(values, dict) else {}
    for param in resource["config"]:
        if not param.get("required"):
            continue
        value = values.get(param["name"], param.get("value"))
        if value is None or value == "" or value == []:
            return False
    for name, field in (("aidp_search", "kds_list"), ("knowledge_base_search", "index_names")):
        if name in resource.get("names", []) and not selection_values(values.get(field)):
            return False
    return True


def runtime_input_contract(resource: dict, injected: set[str]) -> list[dict]:
    """Expose only task inputs. Configuration metadata and defaults stay private."""
    inputs = resource["inputs"]
    properties = inputs.get("properties")
    if not isinstance(properties, dict):
        properties = inputs
    required = inputs.get("required")
    required_names = set(required) if isinstance(required, list) else set()
    private_names = injected | {
        entry["name"] for entry in resource["config"] if isinstance(entry, dict) and "name" in entry
    } | {"kds_list", "index_names", "headers", "authorization"}
    result = []
    for name, spec in properties.items():
        normalized = str(name).casefold().replace("_", "").replace("-", "")
        if name in private_names or any(marker in normalized for marker in ("password", "secret", "token", "apikey")):
            continue
        if isinstance(spec, str):
            spec = {"type": spec}
        if not isinstance(spec, dict) or not isinstance(spec.get("type"), str):
            continue
        result.append({
            "name": name, "type": spec["type"],
            "required": name in required_names or spec.get("required") is True,
            **({"description": spec["description"]} if isinstance(spec.get("description"), str) else {}),
        })
    return result


def verified_binding_facts(catalog, tools, skills, *, config_ready=_bound_config_ready) -> list[dict]:
    by_ref = {item["candidate_ref"]: item for item in catalog}
    facts: list[dict[str, Any]] = []
    for instance in tools:
        tool_id = instance.get("tool_id")
        resource = by_ref.get(f"tool:{tool_id}")
        if resource is None:
            continue
        params = instance.get("params")
        if not config_ready(resource, params):
            continue
        facts.append({
            "resource_type": "tool",
            "resource_id": tool_id,
            "name": resource["name"],
            "description": resource["description"],
            "runtime_inputs": runtime_input_contract(resource, set(params) if isinstance(params, dict) else set()),
        })
    bound_tools = {f"tool:{row['tool_id']}": row.get("params") for row in tools}
    paired_refs = set()
    for instance in skills:
        skill_id = instance.get("skill_id")
        resource = by_ref.get(f"skill:{skill_id}")
        if resource is None:
            continue
        pair = resource.get("paired_tool_ref")
        operations = {}
        if email := resource.get("email_tool_refs"):
            # Ops imports the catalog formatting helpers without email binding dependencies.
            from infrastructure.official_email_skill import ready_email_tool_refs

            ready = ready_email_tool_refs(resource, bound_tools, instance.get("selected_tool_ids"))
            if not instance.get("uses_shared_tool_config") or not ready:
                continue
            operations = {
                name: runtime_input_contract(by_ref[tool_ref], set(bound_tools[tool_ref] or {}))
                for name, tool_ref in email.items() if tool_ref in ready
            }
            paired_refs.update(ready)
        elif pair:
            if (not instance.get("uses_shared_tool_config") or pair not in bound_tools
                    or not config_ready(resource, bound_tools[pair])):
                continue
            paired_refs.add(pair)
        elif not config_ready(resource, instance.get("config_values")):
            continue
        facts.append({
            "resource_type": "skill",
            "resource_id": skill_id,
            "name": resource["name"],
            "description": resource["description"],
            "runtime_inputs": runtime_input_contract(by_ref[pair], set(bound_tools[pair] or {}))
            if pair else [],
            **({"email_operations": operations} if operations else {}),
        })
    facts = [item for item in facts if f'{item["resource_type"]}:{item["resource_id"]}' not in paired_refs]
    facts.sort(key=lambda item: (item["resource_type"], item["resource_id"]))
    return facts


def verified_binding_refs(facts):
    refs = set()
    for item in facts:
        ref = f'{item["resource_type"]}:{item["resource_id"]}'
        refs.add(ref)
        refs.update(f"{ref}:{operation}" for operation in item.get("email_operations", {}))
    return refs
