# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Service layer for human-facing tool display text.

Resolves stored sources (manual > seed > protocol) into a single value per locale;
the client only falls back from a null value to the raw tool name / English description.
Editability reuses the owning MCP service's write permission and excludes OpenAPI
tools (shared ``outer-apis`` usage cannot locate a unique owning service).
"""

import logging
from typing import Dict, List, Optional, Set

from contracts.constants.constants import (
    CAN_EDIT_ALL_USER_ROLES,
    PERMISSION_EDIT,
    PERMISSION_READ,
    SYSTEM_MANAGED_TOOL_NAMES,
)
from contracts.errors.exceptions import ForbiddenError, NotFoundException
from contracts.access.roles import has_any_role, roles_from_record
from management.db.identity.user_tenant import get_user_tenant_by_user_id
from management.db.mcp.remote import get_mcp_record_by_id_and_tenant
from management.db.tool.display_text_repository import (
    UNSET,
    query_display_text_by_tool_ids,
    query_seed_display_text_by_names,
    upsert_manual_display_text,
    upsert_protocol_display_name,
)
from management.db.tool.repository import query_tools_by_ids, query_tools_by_source_and_usage


logger = logging.getLogger(__name__)

SUPPORTED_LOCALES = ("zh", "en")
OPENAPI_USAGE = "outer-apis"


def _first_nonempty(*values) -> Optional[str]:
    for value in values:
        if value is not None and str(value).strip():
            return value
    return None


def _normalize(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _resolve_pack(tenant_by_locale: Dict, seed_by_locale: Dict) -> Dict:
    pack = {}
    for locale in SUPPORTED_LOCALES:
        row = tenant_by_locale.get(locale)
        seed = seed_by_locale.get(locale)
        manual_name = row.get("display_name") if row and row.get("name_source") == "manual" else None
        protocol_name = row.get("display_name") if row and row.get("name_source") == "protocol" else None
        manual_description = (
            row.get("display_description") if row and row.get("description_source") == "manual" else None
        )
        name = _first_nonempty(
            manual_name,
            seed.get("display_name") if seed else None,
            protocol_name,
        )
        description = _first_nonempty(
            manual_description,
            seed.get("display_description") if seed else None,
        )
        pack[locale] = {"display_name": name, "display_description": description}
    return pack


def _build_maps(tools: List[Dict]):
    tool_ids = [t["tool_id"] for t in tools if t.get("tool_id") is not None]
    local_names = [t["name"] for t in tools if t.get("source") == "local"]
    tenant_map: Dict = {}
    for row in query_display_text_by_tool_ids(tool_ids):
        tenant_map.setdefault(row["tool_id"], {})[row["locale"]] = row
    seed_map: Dict = {}
    for row in query_seed_display_text_by_names(local_names):
        seed_map.setdefault(row["tool_name"], {})[row["locale"]] = row
    return tenant_map, seed_map


def attach_display_text(tools: List[Dict]) -> None:
    """Attach a resolved ``display_text`` pack to each tool dict in place."""
    tenant_map, seed_map = _build_maps(tools)
    for tool in tools:
        seed = seed_map.get(tool["name"], {}) if tool.get("source") == "local" else {}
        tool["display_text"] = _resolve_pack(tenant_map.get(tool.get("tool_id"), {}), seed)


def compute_editable_usages(tenant_id: str, user_id: Optional[str]) -> Set[str]:
    """MCP service names (usage values) the user may edit, excluding OpenAPI tools."""
    if not user_id:
        return set()
    # Imported lazily: mcp.service imports tool.configuration, which imports this module.
    from management.services.mcp.service import list_visible_mcp_records

    records, user_groups = list_visible_mcp_records(tenant_id, user_id)
    user_tenant_record = get_user_tenant_by_user_id(user_id) or {}
    can_edit_all = has_any_role(roles_from_record(user_tenant_record), CAN_EDIT_ALL_USER_ROLES)
    editable: Set[str] = set()
    for record in records:
        created_by = record.get("created_by") or record.get("user_id")
        permission = (
            PERMISSION_EDIT
            if can_edit_all or str(created_by) == str(user_id)
            else PERMISSION_READ
        )
        if record.get("group_ids") is None:
            permission = PERMISSION_EDIT
        if permission == PERMISSION_READ and user_groups:
            record_group_ids = (record.get("group_ids") or "").strip()
            if record_group_ids:
                allowed = [g.strip() for g in record_group_ids.split(",") if g.strip()]
                if any(g in allowed for g in user_groups):
                    if (record.get("ingroup_permission") or "READ_ONLY").upper() == "EDIT":
                        permission = PERMISSION_EDIT
        if permission == PERMISSION_EDIT:
            name = record.get("mcp_name")
            if name and name != OPENAPI_USAGE:
                editable.add(name)
    return editable


def is_tool_editable(tool: Dict, editable_usages: Set[str]) -> bool:
    usage = tool.get("usage")
    return (
        tool.get("source") == "mcp"
        and usage not in (None, "", OPENAPI_USAGE)
        and usage in editable_usages
    )


def attach_editable_flags(tools: List[Dict], tenant_id: str, user_id: Optional[str]) -> None:
    """Attach ``display_text_editable`` to each tool, short-circuiting without MCP tools."""
    has_mcp = any(t.get("source") == "mcp" for t in tools)
    editable_usages = compute_editable_usages(tenant_id, user_id) if has_mcp else set()
    for tool in tools:
        tool["display_text_editable"] = is_tool_editable(tool, editable_usages)


def get_managed_display_text() -> Dict:
    """Display text packs for system-managed tools (excluded from /tool/list)."""
    names = sorted(SYSTEM_MANAGED_TOOL_NAMES)
    seed_map: Dict = {}
    for row in query_seed_display_text_by_names(names):
        seed_map.setdefault(row["tool_name"], {})[row["locale"]] = row
    return {name: _resolve_pack({}, seed_map.get(name, {})) for name in names}


def enrich_mcp_tools(tools: List[Dict], *, tenant_id: str, user_id: Optional[str], mcp_id: int) -> None:
    """Attach tool_id, display_text and display_text_editable to live-scanned MCP tools.

    Regular MCP tools match registry rows by name + source=mcp + usage=mcp_name;
    API-type (OpenAPI) services share usage="outer-apis" and are never editable.
    Tools not yet persisted get tool_id=None and a null display pack.
    """
    record = get_mcp_record_by_id_and_tenant(mcp_id=mcp_id, tenant_id=tenant_id)
    if not record:
        for tool in tools:
            tool.setdefault("tool_id", None)
            tool["display_text"] = _resolve_pack({}, {})
            tool["display_text_editable"] = False
        return
    config_json = record.get("config_json")
    is_api_type = isinstance(config_json, dict) and "openapi" in config_json
    usage = OPENAPI_USAGE if is_api_type else record.get("mcp_name")
    registry = query_tools_by_source_and_usage(tenant_id, "mcp", usage)
    by_name = {t["name"]: t for t in registry}
    editable_usages = set() if is_api_type else compute_editable_usages(tenant_id, user_id)
    for tool in tools:
        reg = by_name.get(tool.get("name"))
        tool["tool_id"] = reg.get("tool_id") if reg else None
        tool["source"] = "mcp"
        tool["usage"] = usage
        tool.pop("protocol_title", None)
    attach_display_text(tools)
    for tool in tools:
        tool["display_text_editable"] = is_tool_editable(tool, editable_usages)


def capture_protocol_titles(mcp_tools: List, tenant_id: str, user_id: str) -> None:
    """Persist captured MCP protocol titles as default display names after a scan.

    Runs after tool rows are persisted so tool ids exist. Writes protocol rows only;
    manual text is never overwritten and model-facing descriptions are untouched.
    A renamed tool's new row gets the title from this scan; old rows keep their text.
    """
    by_usage: Dict = {}
    for tool in mcp_tools:
        title = getattr(tool, "protocol_title", None)
        if title:
            by_usage.setdefault(getattr(tool, "usage", None), {})[getattr(tool, "name", None)] = title
    for usage, name_title in by_usage.items():
        if not usage:
            continue
        for reg in query_tools_by_source_and_usage(tenant_id, "mcp", usage):
            title = name_title.get(reg["name"])
            if title:
                upsert_protocol_display_name(
                    tool_id=reg["tool_id"], display_name=title, user_id=user_id
                )


def update_display_text(
    *,
    tool_id: int,
    locale: str,
    display_name=UNSET,
    display_description=UNSET,
    tenant_id: str,
    user_id: str,
) -> Dict:
    """Validate ownership/permission and write the submitted display fields; return the pack.

    ``UNSET`` fields are left unchanged (value and source), so editing only the
    description keeps a protocol-sourced name refreshing on later scans.
    """
    tools = query_tools_by_ids([tool_id])
    tool = next((t for t in tools if t.get("author") == tenant_id), None)
    if tool is None:
        raise NotFoundException("Tool not found")
    usage = tool.get("usage")
    if tool.get("source") != "mcp" or usage in (None, "", OPENAPI_USAGE):
        raise ForbiddenError("Display text editing is limited to MCP protocol tools")
    if usage not in compute_editable_usages(tenant_id, user_id):
        raise ForbiddenError("No edit permission for this tool's MCP service")
    if display_name is not UNSET or display_description is not UNSET:
        upsert_manual_display_text(
            tool_id=tool_id,
            locale=locale,
            display_name=_normalize(display_name) if display_name is not UNSET else UNSET,
            display_description=_normalize(display_description) if display_description is not UNSET else UNSET,
            user_id=user_id,
        )
    tenant_map, seed_map = _build_maps([tool])
    seed = seed_map.get(tool["name"], {}) if tool.get("source") == "local" else {}
    return _resolve_pack(tenant_map.get(tool_id, {}), seed)
