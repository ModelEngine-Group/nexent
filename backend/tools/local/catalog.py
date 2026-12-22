# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import importlib
import inspect
import json
from typing import List, Dict


def get_local_tools_classes() -> List[type]:
    """
    Get all tool classes from the nexent.core.tools package.

    Tools whose class-level ``category`` attribute is one of the SDK-internal
    categories (see ``ToolCategory``) are filtered out so they do not appear
    in the user-facing tool picker. These tools are injected by the SDK
    itself at agent construction time and must not be user-configurable.

    Returns:
        List of tool class objects
    """
    tools_package = importlib.import_module('nexent.core.tools')
    tools_classes = []
    for name in dir(tools_package):
        obj = getattr(tools_package, name)
        if inspect.isclass(obj) and not _is_internal_tool(obj):
            tools_classes.append(obj)
    return tools_classes


def _is_internal_tool(tool_class: type) -> bool:
    """Return True if the tool class is SDK-internal and must be hidden from
    user-facing tool pickers.

    Tools opt-in by setting ``category = ToolCategory.<INTERNAL>.value``
    on the class body. Today only ``ToolCategory.PLANNING`` is internal;
    new internal categories (e.g. future tracing / debug tools) can be
    added here without touching any tool code.
    """
    try:
        from nexent.core.utils.tools_common_message import ToolCategory
    except ImportError:
        return False
    category = getattr(tool_class, "category", None)
    if category is None:
        return False
    internal_categories = {ToolCategory.PLANNING.value}
    return category in internal_categories


def get_local_tools_description_zh() -> Dict[str, Dict]:
    """
    Get description_zh for all local tools from SDK (not persisted to DB).

    Returns:
        Dict mapping tool name to {"description_zh": ..., "params": [...], "inputs": {...}}
    """
    return describe_local_tools(get_local_tools_classes())


def describe_local_tools(tools_classes: list[type]) -> dict:
    result = {}
    for tool_class in tools_classes:
        tool_name = getattr(tool_class, 'name')

        description_zh = getattr(tool_class, 'description_zh', None)

        init_param_descriptions = getattr(tool_class, 'init_param_descriptions', {})

        init_params_list = []
        sig = inspect.signature(tool_class.__init__)
        for param_name, param in sig.parameters.items():
            if param_name == "self":
                continue

            # Check if parameter has a default value and if it should be excluded
            if param.default != inspect.Parameter.empty:
                if hasattr(param.default, 'exclude') and param.default.exclude:
                    continue

            # Note: Pydantic Field doesn't have description_zh attribute
            param_description_zh = getattr(param.default, 'description_zh', None) if hasattr(param.default, 'description_zh') else None

            if param_description_zh is None and param_name in init_param_descriptions:
                param_description_zh = init_param_descriptions[param_name].get('description_zh')

            init_params_list.append({
                "name": param_name,
                "description_zh": param_description_zh
            })

        # Store complete inputs definition for runtime alignment
        tool_inputs = getattr(tool_class, 'inputs', {})
        inputs_complete = {}
        if isinstance(tool_inputs, dict):
            for key, value in tool_inputs.items():
                if isinstance(value, dict):
                    inputs_complete[key] = value

        result[tool_name] = {
            "description_zh": description_zh,
            "params": init_params_list,
            "inputs": inputs_complete
        }
    from contracts.knowledge.tool import knowledge_tool_info

    definition = knowledge_tool_info()
    result[definition.name] = {
        "description_zh": definition.description_zh,
        "params": [{"name": item["name"], "description_zh": None} for item in definition.params],
        "inputs": json.loads(definition.inputs),
    }
    return result


def apply_local_tool_descriptions(tool: dict, sdk_info: dict) -> None:
    """Apply the SDK localization used in the runtime catalog."""
    tool["description_zh"] = sdk_info.get("description_zh")
    raw_inputs = tool.get("inputs", "{}")
    try:
        inputs = json.loads(raw_inputs) if isinstance(raw_inputs, str) else raw_inputs
        if isinstance(inputs, dict):
            sdk_inputs = sdk_info.get("inputs", {})
            for key, value in inputs.items():
                if isinstance(value, dict) and not value.get("description_zh") and key in sdk_inputs:
                    value["description_zh"] = sdk_inputs[key].get("description_zh")
            tool["inputs"] = json.dumps(inputs, ensure_ascii=False)
    except (json.JSONDecodeError, TypeError):
        pass


def project_catalog_tool(tool: dict, local_tool_descriptions: dict) -> dict:
    """Overlay current SDK tool input metadata on a stored catalog record."""
    # Always use SDK inputs for local tools to stay in sync with current tool code
    tool_name = tool.get("name")
    is_local = tool.get("source") == "local"
    sdk_info = local_tool_descriptions.get(tool_name) if is_local else None

    if is_local and tool_name == "deepseek_search" and sdk_info:
        tool = dict(tool)
        current_params = {param["name"]: param for param in sdk_info.get("params", [])}
        tool["params"] = [
            {**param, "description_zh": current_params[param["name"]].get("description_zh")}
            for param in tool.get("params", []) if param.get("name") in current_params
        ]

    if is_local and sdk_info:
        description_zh = sdk_info.get("description_zh")

        # Merge params description_zh from SDK (independent of tool-level description_zh)
        params = [dict(param) for param in tool.get("params") or []]
        if params:
            for param in params:
                if not param.get("description_zh"):
                    for sdk_param in sdk_info.get("params", []):
                        if sdk_param.get("name") == param.get("name"):
                            param["description_zh"] = sdk_param.get(
                                "description_zh"
                            )
                            break
            tool = {**tool, "params": params}

        # Merge SDK inputs: use DB as base, merge description_zh for existing keys,
        # add new keys from SDK. This ensures new inputs like kds_list appear even
        # if the DB record was created before the field was added to the SDK.
        inputs_str = tool.get("inputs", "{}")
        try:
            inputs = (
                json.loads(inputs_str)
                if isinstance(inputs_str, str)
                else (inputs_str or {})
            )
            sdk_inputs = sdk_info.get("inputs", {})

            if isinstance(inputs, dict):
                for key, value in inputs.items():
                    if isinstance(value, dict) and key in sdk_inputs:
                        sdk_desc_zh = sdk_inputs[key].get("description_zh")
                        if sdk_desc_zh:
                            value["description_zh"] = sdk_desc_zh

                for key, sdk_value in sdk_inputs.items():
                    if key not in inputs:
                        inputs[key] = sdk_value

                inputs_str = json.dumps(inputs, ensure_ascii=False)
        except (json.JSONDecodeError, TypeError):
            pass
    else:
        description_zh = tool.get("description_zh")
        inputs_str = tool.get("inputs", "{}")

    return {**tool, "description_zh": description_zh, "inputs": inputs_str}
