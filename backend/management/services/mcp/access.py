# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Record-level entry checks for MCP management, kept apart from the service module so routes can stub them."""

from typing import Iterable

from contracts.errors.exceptions import ForbiddenError, McpNotFoundError, ResourceBindingError
from infrastructure.mcp_access import resolve_mcp_grant
from contracts.monitoring.events import LOCAL_MCP_NAME
from infrastructure.rdb.account_access import get_user_role_by_tenant
from management.db.mcp.remote import get_mcp_record_by_id_and_tenant, get_mcp_records_by_tenant
from permission.authorization.grants import GrantAction


def load_visible_mcp_record(mcp_id: int, tenant_id: str, user_id: str) -> tuple[dict, GrantAction | None]:
    """Return a record and the caller's access to it.

    A service the caller holds no grant for is answered as not found, the same
    way the list leaves it out. The caller's role is read within the tenant of
    the service, so a role held in another tenant grants nothing here.
    """
    record = get_mcp_record_by_id_and_tenant(mcp_id=mcp_id, tenant_id=tenant_id)
    if not record:
        raise McpNotFoundError("MCP record not found")
    user_role = get_user_role_by_tenant(user_id=user_id, tenant_id=tenant_id)
    grant = resolve_mcp_grant(record, user_id=user_id, user_role=user_role)
    if grant is None:
        raise McpNotFoundError("MCP record not found")
    return record, grant


def require_mcp_edit(mcp_id: int, tenant_id: str, user_id: str) -> dict:
    """Return the record when the caller may edit it.

    Raises:
        McpNotFoundError: The service is unknown or the caller holds no grant.
        ForbiddenError: The caller may only view the service.
    """
    record, grant = load_visible_mcp_record(mcp_id, tenant_id, user_id)
    if grant != GrantAction.EDIT:
        raise ForbiddenError("No permission to edit this MCP service")
    return record


def require_visible_container(tenant_id: str, container_id: str, user_id: str) -> None:
    """Refuse a container whose MCP service the caller cannot see.

    A container without an MCP record is not a granted resource and keeps its
    current behaviour. A container with a record the caller holds no grant for
    is answered as not found.

    Raises:
        McpNotFoundError: The caller cannot see the container's MCP service.
    """
    for record in get_mcp_records_by_tenant(tenant_id=tenant_id) or []:
        if str(record.get("container_id") or "") == str(container_id):
            load_visible_mcp_record(record.get("mcp_id"), tenant_id, user_id)
            return


def _is_api_type_record(record: dict) -> bool:
    config_json = record.get("config_json")
    return isinstance(config_json, dict) and "openapi" in config_json


def _sanitize_tool_name(name: str) -> str:
    """Sanitise a tool name the way tool discovery does when it stores a tool."""
    from mcpadapt.smolagents_adapter import _sanitize_function_name

    return _sanitize_function_name(name)


def mcp_tool_owner_names(tool: dict, records: list[dict]) -> set[str]:
    """Return the names of the MCP services that govern a tool.

    An empty result means that no service of the tenant governs the tool: a
    local or LangChain tool, a platform tool served by the tenant MCP server,
    or the tool of a service that no longer exists.

    A tool scanned from an MCP record carries the record's name as ``usage``.
    The tools of API-type services are all served by the tenant MCP server
    under one shared ``usage`` and are named ``<service name>_<tool name>``,
    so they are attributed by that prefix. A name can match more than one
    service (``weather`` and ``weather_api``); every match is an owner.
    """
    if tool.get("source") != "mcp" or not tool.get("usage"):
        return set()
    usage = str(tool.get("usage"))
    if usage != LOCAL_MCP_NAME:
        return {usage} if any(record.get("mcp_name") == usage for record in records) else set()

    raw_name = str(tool.get("origin_name") or tool.get("name") or "")
    keeps_raw_name = bool(tool.get("origin_name"))
    owners = set()
    for record in records:
        if not _is_api_type_record(record):
            continue
        service_name = str(record.get("mcp_name") or "")
        if not service_name:
            continue
        if keeps_raw_name:
            # Every scanned tool keeps the name the server reported.
            if raw_name.startswith(service_name + "_"):
                owners.add(service_name)
            continue
        # Older rows keep only the sanitised name. Sanitising works character
        # by character, so "<service name>_" stays the prefix of every tool
        # name of the service.
        prefix = _sanitize_tool_name(service_name + "_")
        if prefix.strip("_") and raw_name.startswith(prefix):
            owners.add(service_name)
    return owners


def mcp_tools_without_grant(
    tools: Iterable[dict], tenant_id: str, user_id: str | None, *, strict: bool = False,
) -> set[int]:
    """Return the ids of the MCP tools the caller may not bind to an Agent.

    A tool is governed by the grants of the MCP service it belongs to, and
    any grant (view, edit or use) is enough to bind it. Tools that belong to
    no service of the tenant are not governed. Nothing is read from the
    database unless an MCP tool is among ``tools``.

    With ``strict`` a failed grant lookup propagates, so a write that depends
    on it does not happen. Otherwise the lookup's fallback applies: the
    caller's own services stay usable and every other governed tool is
    returned. Without a user nothing governed may be bound.
    """
    mcp_tools = [tool for tool in tools if tool.get("source") == "mcp" and tool.get("usage")]
    if not mcp_tools:
        return set()
    records = get_mcp_records_by_tenant(tenant_id=tenant_id) or []
    owners = {tool["tool_id"]: mcp_tool_owner_names(tool, records) for tool in mcp_tools}
    governed = {tool_id for tool_id, names in owners.items() if names}
    if not governed:
        return set()
    if not user_id:
        return governed

    from management.services.mcp.service import load_visible_mcp_records

    visible_records, _ = load_visible_mcp_records(tenant_id, user_id, strict=strict)
    visible_names = {str(record.get("mcp_name")) for record in visible_records}
    return {tool_id for tool_id in governed if not owners[tool_id] <= visible_names}


def require_visible_mcp_tools(tools: Iterable[dict], tenant_id: str, user_id: str | None) -> None:
    """Refuse to bind tools of MCP services the caller holds no grant for.

    Raises:
        ResourceBindingError: ``resource_not_visible`` when a tool belongs to
            an MCP service the caller cannot see.
    """
    if mcp_tools_without_grant(tools, tenant_id, user_id, strict=True):
        raise ResourceBindingError("resource_not_visible")
