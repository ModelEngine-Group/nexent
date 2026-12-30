# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Service layer for MCP tool description editing.

Built-in local tool descriptions are seeded in ``ag_tool_info_t`` and are not
editable through this service. Only tenant-owned MCP protocol tools can be
edited, reusing the owning MCP service's write permission and excluding
OpenAPI tools (shared ``outer-apis`` usage cannot locate a unique service).
"""

import logging
from typing import Dict, List, Optional, Set

from contracts.errors.exceptions import ForbiddenError, NotFoundException
from management.db.mcp.remote import get_mcp_record_by_id_and_tenant
from management.db.tool.repository import (
    query_tools_by_ids,
    query_tools_by_source_and_usage,
    update_tool_localized_description,
)
from permission.authorization.grants import GrantAction


logger = logging.getLogger(__name__)

SUPPORTED_LOCALES = ("zh", "en")
OPENAPI_USAGE = "outer-apis"


def _normalize(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def compute_editable_usages(tenant_id: str, user_id: Optional[str]) -> Set[str]:
    """MCP service names (usage values) the user may edit, excluding OpenAPI tools."""
    if not user_id:
        return set()
    # Imported lazily: mcp.service imports tool.configuration, which imports this module.
    from management.db.mcp.remote import get_mcp_records_by_tenant
    from management.services.mcp.service import load_visible_mcp_records

    _, grants_by_mcp_id = load_visible_mcp_records(tenant_id, user_id)
    grants_by_name: Dict[str, List] = {}
    for record in get_mcp_records_by_tenant(tenant_id):
        config_json = record.get("config_json")
        if isinstance(config_json, dict) and "openapi" in config_json:
            continue
        name = record.get("mcp_name")
        if name and name != OPENAPI_USAGE:
            grants_by_name.setdefault(name, []).append(grants_by_mcp_id.get(record.get("mcp_id")))
    # A tool row only stores the MCP service name, so duplicate legacy names are
    # ambiguous. Grant edit access only when every tenant duplicate is editable.
    return {
        name
        for name, grants in grants_by_name.items()
        if grants and all(grant == GrantAction.EDIT for grant in grants)
    }


def is_tool_editable(tool: Dict, editable_usages: Set[str]) -> bool:
    usage = tool.get("usage")
    return (
        tool.get("source") == "mcp"
        and usage not in (None, "", OPENAPI_USAGE)
        and usage in editable_usages
    )


def attach_description_editable(tools: List[Dict], tenant_id: str, user_id: Optional[str]) -> None:
    """Attach ``description_editable`` to each tool, short-circuiting without MCP tools."""
    has_mcp = any(t.get("source") == "mcp" for t in tools)
    editable_usages = compute_editable_usages(tenant_id, user_id) if has_mcp else set()
    for tool in tools:
        tool["description_editable"] = is_tool_editable(tool, editable_usages)


def enrich_mcp_tools(tools: List[Dict], *, tenant_id: str, user_id: Optional[str], mcp_id: int) -> None:
    """Attach tool_id, persisted descriptions and description_editable to live MCP tools.

    Regular MCP tools match registry rows by name + source=mcp + usage=mcp_name;
    API-type (OpenAPI) services share usage="outer-apis" and are never editable.
    Tools not yet persisted keep their live protocol description and tool_id=None.
    """
    record = get_mcp_record_by_id_and_tenant(mcp_id=mcp_id, tenant_id=tenant_id)
    if not record:
        for tool in tools:
            tool.setdefault("tool_id", None)
            tool.setdefault("description", None)
            tool.setdefault("description_zh", None)
            tool.setdefault("description_en", None)
            tool["description_editable"] = False
        return
    config_json = record.get("config_json")
    is_api_type = isinstance(config_json, dict) and "openapi" in config_json
    usage = OPENAPI_USAGE if is_api_type else record.get("mcp_name")
    registry = query_tools_by_source_and_usage(tenant_id, "mcp", usage)
    by_name = {t["name"]: t for t in registry}
    editable_usages = set() if is_api_type else compute_editable_usages(tenant_id, user_id)
    for tool in tools:
        reg = by_name.get(tool.get("name"))
        if reg:
            tool["tool_id"] = reg.get("tool_id")
            tool["description"] = reg.get("description")
            tool["description_zh"] = reg.get("description_zh")
            tool["description_en"] = reg.get("description_en")
        else:
            tool["tool_id"] = None
            tool.setdefault("description_zh", None)
            tool.setdefault("description_en", None)
        tool["source"] = "mcp"
        tool["usage"] = usage
    for tool in tools:
        tool["description_editable"] = is_tool_editable(tool, editable_usages)


def update_tool_description(
    *,
    tool_id: int,
    locale: str,
    description: Optional[str],
    tenant_id: str,
    user_id: str,
) -> Dict:
    """Validate ownership/permission and write one localized MCP description."""
    tools = query_tools_by_ids([tool_id])
    tool = next((t for t in tools if t.get("author") == tenant_id), None)
    if tool is None:
        raise NotFoundException("Tool not found")
    usage = tool.get("usage")
    if tool.get("source") != "mcp" or usage in (None, "", OPENAPI_USAGE):
        raise ForbiddenError("Description editing is limited to MCP protocol tools")
    if usage not in compute_editable_usages(tenant_id, user_id):
        raise ForbiddenError("No edit permission for this tool's MCP service")
    normalized = _normalize(description)
    if not update_tool_localized_description(
        tool_id=tool_id,
        tenant_id=tenant_id,
        locale=locale,
        description=normalized,
        user_id=user_id,
    ):
        raise NotFoundException("Tool not found")
    updated = query_tools_by_ids([tool_id])
    row = next((item for item in updated if item.get("author") == tenant_id), None)
    if row is None:
        raise NotFoundException("Tool not found")
    return {
        "tool_id": tool_id,
        "description": row.get("description"),
        "description_zh": row.get("description_zh"),
        "description_en": row.get("description_en"),
        "description_editable": True,
    }
