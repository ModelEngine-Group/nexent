# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Build the Creator catalog from authorized tenant tools and Skills."""

from typing import Any

from contracts.constants.constants import SYSTEM_MANAGED_TOOL_NAMES
from contracts.tool import ToolSourceEnum

from infrastructure.nl2agent_binding_facts import (
    _collapse_whitespace,
    _flatten_resource_text,
    _normalize_labels,
    _normalize_skill_config,
    _normalize_tool_config,
    _parse_tool_inputs,
)
from infrastructure.official_skill_packages import OFFICIAL_EMAIL_PACKAGE, OFFICIAL_EMAIL_TOOLS, OFFICIAL_TOOL_PACKAGES
from infrastructure.official_email_skill import EMAIL_OPERATIONS
from infrastructure.official_skill_rollout import recommendation_preferred, shared_write_enabled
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

    local_tools = {item["candidate_ref"]: item for item in catalog if item["source"] == "LOCAL_TOOL"}
    for skill in skills:
        skill_id = skill.get("skill_id")
        name = str(skill.get("name") or "")
        if policy and policy.blocks_skill(name, skill_id):
            continue
        if not isinstance(skill_id, int) or skill_id <= 0 or not name:
            continue
        source = skill.get("official_package")
        package = source.get("name") if isinstance(source, dict) else None
        trusted = skill.get("config_source") == "tool" or (
            isinstance(package, str) and package in OFFICIAL_TOOL_PACKAGES
        )
        pair = None
        email_tools = {}
        if trusted:
            ids = skill.get("tool_ids") or []
            if not skill.get("official_manifest_available"):
                continue
            if package == OFFICIAL_EMAIL_PACKAGE:
                email_tools = _email_tool_refs(local_tools.get(f"tool:{tool_id}") for tool_id in ids)
                if not email_tools:
                    continue
            else:
                if len(ids) != 1 or (pair := local_tools.get(f"tool:{ids[0]}")) is None:
                    continue
        catalog.append({
            "candidate_ref": f"skill:{skill_id}",
            "resource_type": "skill",
            "source": "INSTALLED_SKILL",
            "name": name,
            "description": _collapse_whitespace(str(skill.get("description") or "")),
            "names": [name, *pair["names"]] if pair else [name],
            "labels": _normalize_labels(skill.get("tags")),
            "descriptions": [
                str(skill.get("description") or ""),
                str(skill.get("content") or "")[:4000],
            ],
            "interfaces": _flatten_resource_text({
                "config_schemas": skill.get("config_schemas"),
                "tool_ids": skill.get("tool_ids"),
            }),
            "config": pair["config"] if pair else _normalize_skill_config(skill),
            **({"paired_tool_ref": pair["candidate_ref"], "official_package_name": package} if pair else {}),
            **({"email_tool_refs": email_tools, "official_package_name": package} if email_tools else {}),
            "form_kind": "SKILL_CONFIG",
            "inputs": {},
            "installed": True,
            "quality": 1.0,
        })
    return catalog


def _email_tool_refs(tools):
    groups = {}
    for tool in tools:
        if tool and tool["name"] in OFFICIAL_EMAIL_TOOLS:
            groups.setdefault(tool["name"], []).append(tool["candidate_ref"])
    return {name: refs[0] for name, refs in groups.items() if len(refs) == 1}


def _present_email_capability(item, dependencies, tools_by_ref, *, preferred):
    for ref in dependencies.values():
        item = _present_tool_capability(item, tools_by_ref[ref])
        item.pop("paired_tool_ref", None)
    config = [{"name": f"{EMAIL_OPERATIONS[name][0]}_enabled", "type": "boolean", "required": False}
              for name in dependencies]
    return {**item, "config": config, "email_tool_refs": dependencies, "email_preferred": preferred}


def recommendation_catalogs(
    installed: list[dict], installable: list[dict], *, tenant_id: str, ready_refs: set[str] = frozenset(),
) -> tuple[list[dict], list[dict]]:
    """Substitute only an eligible official Skill for its exact Local Tool."""
    from collections import defaultdict

    tools_by_name = defaultdict(list)
    tools_by_ref = {}
    for item in installed:
        if item.get("source") == "LOCAL_TOOL":
            tools_by_name[item["name"]].append(item)
            tools_by_ref[item["candidate_ref"]] = item

    chosen = set()
    visible = []
    installed_email = False
    for item in sorted(installed, key=lambda entry: entry["candidate_ref"]):
        if dependencies := item.get("email_tool_refs"):
            package = item["official_package_name"]
            if not installed_email and shared_write_enabled(tenant_id, package):
                visible.append(_present_email_capability(item, dependencies, tools_by_ref,
                               preferred=recommendation_preferred(tenant_id, package)))
                installed_email = True
            continue
        pair = item.get("paired_tool_ref")
        if pair is None:
            visible.append(item)
            continue
        package = item.get("official_package_name")
        if pair not in tools_by_ref or not shared_write_enabled(tenant_id, package):
            continue
        if not recommendation_preferred(tenant_id, package):
            visible.append(item)
        elif pair not in ready_refs and pair not in chosen:
            visible.append(_present_tool_capability(item, tools_by_ref[pair]))
            chosen.add(pair)
    eligible_official = []
    for item in sorted(installable, key=lambda entry: entry["candidate_ref"]):
        if names := item.get("declared_tool_names"):
            package = item["name"]
            dependencies = _email_tool_refs(tool for name in names for tool in tools_by_name.get(name, []))
            if dependencies and not installed_email and shared_write_enabled(tenant_id, package):
                eligible_official.append(_present_email_capability(item, dependencies, tools_by_ref,
                                         preferred=recommendation_preferred(tenant_id, package)))
            continue
        dependency = item.get("declared_tool_name")
        if dependency is None:
            eligible_official.append(item)
            continue
        package = item["name"]
        if not shared_write_enabled(tenant_id, package):
            continue
        matches = tools_by_name.get(dependency, [])
        if len(matches) != 1:
            continue
        tool = matches[0]
        pair = tool["candidate_ref"]
        if not recommendation_preferred(tenant_id, package):
            eligible_official.append(_present_tool_capability(item, tool))
        elif pair not in ready_refs and pair not in chosen:
            eligible_official.append(_present_tool_capability(item, tool))
            chosen.add(pair)
    return [item for item in visible if item["candidate_ref"] not in chosen], eligible_official


def _present_tool_capability(item, tool):
    """Keep lexical and semantic recall of the underlying authorized capability."""
    return {
        **item, "paired_tool_ref": tool["candidate_ref"],
        **{key: list(dict.fromkeys([*item.get(key, []), *tool.get(key, [])]))
           for key in ("names", "descriptions", "labels", "interfaces")},
    }
