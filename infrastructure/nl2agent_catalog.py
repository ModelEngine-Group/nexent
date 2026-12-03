# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Build the Creator catalog from authorized tenant tools and Skills."""

from typing import Any

from contracts.constants.constants import SYSTEM_MANAGED_TOOL_NAMES
from contracts.tool import ToolSourceEnum

from infrastructure.nl2agent_binding_facts import (
    _collapse_whitespace,
    _normalize_skill_config,
    _normalize_tool_config,
    _parse_tool_inputs,
)
from infrastructure.nl2agent_tool_config import (
    NL2A_MCP_LEGACY_TOOL_NAMES,
    NL2A_MCP_TOOL_NAMES,
    SEARCH_UNINSTALLED_RESOURCES_NAME,
)


_LOCAL_KNOWLEDGE_TOOL_NAMES = frozenset({
    "knowledge_base_search",
})
_AIDP_KNOWLEDGE_TOOL_NAME = "aidp_search"


def is_recommendable_tool(name: str, *, enable_aidp: bool) -> bool:
    """Return whether a deployment permits NL2Agent to recommend a tool."""
    if enable_aidp:
        return name not in _LOCAL_KNOWLEDGE_TOOL_NAMES
    return name != _AIDP_KNOWLEDGE_TOOL_NAME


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



def build_creator_catalog(tools, skills, visible_mcp_names, *, policy, enable_aidp: bool) -> list[dict]:
    """Apply the same filtering to search catalogs and persisted binding facts."""
    internal_names = {
        *NL2A_MCP_LEGACY_TOOL_NAMES,
        *NL2A_MCP_TOOL_NAMES,
        SEARCH_UNINSTALLED_RESOURCES_NAME,
    }
    catalog: list[dict[str, Any]] = []
    for tool in tools:
        source = str(tool.get("source") or "")
        name = str(tool.get("name") or "")
        if (
            source not in {ToolSourceEnum.LOCAL.value, ToolSourceEnum.MCP.value}
            or (source == ToolSourceEnum.MCP.value and tool.get("usage") not in visible_mcp_names)
            or tool.get("is_available") is not True
            or tool.get("blocked_by_denylist")
            or (policy is not None and policy.blocks(name, tool.get("tool_id")))
            or name in SYSTEM_MANAGED_TOOL_NAMES
            or name in internal_names
            or not is_recommendable_tool(name, enable_aidp=enable_aidp)
        ):
            continue
        tool_id = tool.get("tool_id")
        if not isinstance(tool_id, int) or tool_id <= 0:
            continue
        inputs = _parse_tool_inputs(tool.get("inputs"))
        catalog.append({
            "candidate_ref": f"tool:{tool_id}",
            "resource_type": "tool",
            "source": "LOCAL_TOOL" if source == ToolSourceEnum.LOCAL.value else "MCP_TOOL",
            "name": name,
            "description": _collapse_whitespace(str(tool.get("description") or "")),
            "names": [name, str(tool.get("origin_name") or "")],
            "labels": _normalize_labels(tool.get("labels")),
            "descriptions": [
                str(tool.get("description") or ""),
                str(tool.get("description_zh") or ""),
            ],
            "interfaces": _flatten_resource_text({
                "usage": tool.get("usage"),
                "params": tool.get("params"),
                "inputs": inputs,
            }),
            "config": _normalize_tool_config(tool.get("params")),
            "form_kind": "TOOL_CONFIG",
            "mcp_service_name": tool.get("usage") if source == ToolSourceEnum.MCP.value else None,
            "inputs": inputs,
            "installed": True,
            "quality": 1.0,
        })

    for skill in skills:
        skill_id = skill.get("skill_id")
        name = str(skill.get("name") or "")
        if policy and policy.blocks_skill(name, skill_id):
            continue
        if not isinstance(skill_id, int) or skill_id <= 0 or not name:
            continue
        catalog.append({
            "candidate_ref": f"skill:{skill_id}",
            "resource_type": "skill",
            "source": "INSTALLED_SKILL",
            "name": name,
            "description": _collapse_whitespace(str(skill.get("description") or "")),
            "names": [name],
            "labels": _normalize_labels(skill.get("tags")),
            "descriptions": [
                str(skill.get("description") or ""),
                str(skill.get("content") or "")[:4000],
            ],
            "interfaces": _flatten_resource_text({
                "config_schemas": skill.get("config_schemas"),
                "tool_ids": skill.get("tool_ids"),
            }),
            "config": _normalize_skill_config(skill),
            "form_kind": "SKILL_CONFIG",
            "inputs": {},
            "installed": True,
            "quality": 1.0,
        })
    return catalog
