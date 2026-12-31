# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from management.db.tool.repository import update_tool_labels
import asyncio
import importlib
import inspect
import logging
import time
from contextlib import AsyncExitStack
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

import jsonref
import requests
from contracts.constants.environment import AIDP_API_KEY, AIDP_SERVER_URL, AIDP_TENANT_ID, LOCAL_MCP_SERVER, MCP_MANAGEMENT_API, MCP_REQUEST_TIMEOUT_SECONDS, RUNTIME_MCP_TOOL_TIMEOUT_SECONDS
from contracts.errors.messages import ErrorMessage
from contracts.errors.exceptions import AgentDraftEditError, MCPConnectionError, NotFoundException, ResourceBindingError, ToolExecutionException, ValidationError
from contracts.agent.tool import ToolInfo, ToolInstanceInfoRequest, ToolSourceEnum, ToolValidateRequest
from contracts.constants.constants import SYSTEM_MANAGED_TOOL_NAMES
from infrastructure.knowledge_tool_parameters import (
    knowledge_tool_name, project_knowledge_params, project_knowledge_tool, storage_knowledge_params,
)
from tools.local.catalog import project_catalog_tool
from infrastructure.shared_tool_configuration import (
    _apply_param_constraints,
    _coerce_param_value,
    _format_constraint_message,
)
from infrastructure.object_storage.client import minio_client
from management.db.knowledge_base.repository import get_knowledge_name_map_by_index_names
from management.db.tool.outer_api import delete_openapi_service as db_delete_openapi_service
from management.db.tool.outer_api import query_openapi_services_by_tenant, upsert_openapi_service
from management.db.mcp.remote import get_mcp_authorization_token_by_name_and_url, get_mcp_custom_headers_by_name_and_url, get_mcp_records_by_tenant, get_mcp_server_by_name_and_tenant
from management.db.tool.repository import check_tool_list_initialized, create_or_update_tool_by_tool_info, query_all_tools, query_tool_instances_by_id, query_tools_by_ids, query_tools_by_labels, search_last_tool_instance_by_tool_id, update_tool_table_from_scan_tool_list
from management.db.identity.user_tenant import get_user_email_map
from management.services.tool.description import attach_description_editable
from fastmcp import Client
from fastmcp.client.transports import SSETransport, StreamableHttpTransport
from web.client import create_httpx_client
from management.services.agent.authorization import require_agent_draft_edit
from tools.snapshot.mcp import get_tenant_local_mcp_server
from tools.local.catalog import (
    get_local_tools_classes,
    get_local_tools_description_zh,
)
from management.services.tool.common import (
    _ALWAYS_HIDDEN_KNOWLEDGE_TOOLS,
    logger,
)
from management.services.tool.langchain import discover_langchain_modules
from mcpadapt.smolagents_adapter import _sanitize_function_name
from nexent.core.concurrency import run_blocking
from nexent.core.ext_components.aidp.constants import AIDP_SEARCH_TOOL_NAMES
from nexent.core.ext_components.aidp.retrieval_config import prepare_config
from pydantic_core import PydanticUndefined


def _get_tool_record(tool_id: int) -> Optional[Dict[str, Any]]:
    """
    Resolve a tool's DB record so constraints can be read from its ``params`` column.

    Args:
        tool_id: Tool ID

    Returns:
        Tool info dict
    """
    try:
        tools = query_tools_by_ids([tool_id])
    except Exception:
        logger.warning(
            "Failed to load tool %s for constraint validation; skipping", tool_id
        )
        return None
    return tools[0] if tools else None


def _validate_tool_param_ranges(tool_id: int, params: Dict[str, Any]):
    """
    Validate configured parameter values against constraints stored in the DB ``params`` column.

    Args:
        tool_id: Tool ID
        params: Configured parameter values
    """
    tool = _get_tool_record(tool_id)
    if not tool:
        return
    tool_name = tool.get("name") or ""
    for spec in tool.get("params") or []:
        param_name = spec.get("name")
        constraints = spec.get("constraints")
        if not param_name or not constraints:
            continue
        raw_value = params.get(param_name)
        # None means "not configured"; the DB layer drops it and the SDK falls back to its default.
        if raw_value is None:
            continue
        _apply_param_constraints(
            tool_name, param_name, spec.get("type") or "", raw_value, constraints
        )


def _storage_tool_params(tool, params):
    if tool.get("source") not in (None, "local"):
        return params
    try:
        return storage_knowledge_params(knowledge_tool_name(tool["name"], tool.get("class_name")), params)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


def prepare_tool_params(tool, params):
    """Prepare submitted tool parameters once before persistence."""
    params = _storage_tool_params(tool, params)
    if knowledge_tool_name(tool["name"], tool.get("class_name")) in AIDP_SEARCH_TOOL_NAMES:
        try:
            return {**params, **prepare_config(params, {})}
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
    _validate_tool_param_ranges(tool["tool_id"], params)
    return params


def update_tool_info_impl(
    tool_info: ToolInstanceInfoRequest, tenant_id: str, user_id: str
):
    """
    Update tool configuration information

    Args:
        tool_info: ToolInstanceInfoRequest containing tool configuration data
        tenant_id: Tenant ID
        user_id: User ID

    Returns:
        Dictionary containing the updated tool instance

    Raises:
        ValueError: If database update fails
    """
    version_no = getattr(tool_info, "version_no", 0)
    if version_no != 0:
        raise AgentDraftEditError("agent_not_draft")
    require_agent_draft_edit(
        agent_id=tool_info.agent_id,
        tenant_id=tenant_id,
        user_id=user_id,
    )
    tool = next(
        (
            item
            for item in query_all_tools(tenant_id)
            if item.get("tool_id") == tool_info.tool_id
        ),
        None,
    )
    if (
        tool is None
        or tool.get("is_available") is not True
        or tool.get("name") in SYSTEM_MANAGED_TOOL_NAMES
    ):
        raise ResourceBindingError("resource_not_visible")
    if getattr(tool_info, "enabled", True):
        # A new or reconfirmed binding needs a grant for the MCP service the
        # tool belongs to. The service stays invisible: same code and status
        # as an unknown tool.
        from management.services.mcp.access import require_visible_mcp_tools

        require_visible_mcp_tools([tool], tenant_id, user_id)

    tool_info.params = _storage_tool_params(tool, tool_info.params)
    if tool.get("source") == "local":
        from management.services.skill.shared_tool import save_scoped_tool

        shared = save_scoped_tool(tool_info, tenant_id, user_id)
        if shared is not None:
            return shared

    if _is_aidp_search_tool(tool_info.tool_id, knowledge_tool_name(tool["name"], tool.get("class_name"))):
        existing = query_tool_instances_by_id(
            tool_info.agent_id,
            tool_info.tool_id,
            tenant_id,
            version_no,
        )
        existing_params = dict((existing or {}).get("params") or {})
        existing_ids = _parse_kds_list(existing_params.get("kds_list"))
        params = dict(tool_info.params or {})

        # A missing key means the caller did not edit the knowledge scope.
        if "kds_list" not in params:
            params["kds_list"] = existing_ids
        else:
            submitted_ids = _parse_kds_list(params.get("kds_list"))
            try:
                snapshot = _resolve_aidp_snapshot(user_id, tenant_id)
            except Exception as exc:
                new_ids = [
                    kds_id
                    for kds_id in submitted_ids
                    if kds_id not in set(existing_ids)
                ]
                if new_ids:
                    raise ValidationError(
                        "AIDP is unavailable; the knowledge base configuration was not changed"
                    ) from exc
                params["kds_list"] = existing_ids
            else:
                existing_set = set(existing_ids)
                invalid_ids = [
                    kds_id
                    for kds_id in submitted_ids
                    if kds_id not in snapshot.accessible_id_set
                    and kds_id not in existing_set
                ]
                if invalid_ids:
                    raise ValidationError(
                        "aidp_search kds_list contains a knowledge base the user cannot configure"
                    )
                # Only KBs that still exist in the AIDP catalog can be hidden
                # by permission; IDs deleted remotely must not be resurrected.
                hidden_existing = [
                    kds_id
                    for kds_id in existing_ids
                    if kds_id in snapshot.remote_ids
                    and kds_id not in snapshot.accessible_id_set
                ]
                visible_submitted = [
                    kds_id
                    for kds_id in submitted_ids
                    if kds_id in snapshot.accessible_id_set
                ]
                params["kds_list"] = list(
                    dict.fromkeys(hidden_existing + visible_submitted)
                )
        tool_info.params = params

    if tool.get("name") == "deepseek_search":
        try:
            params = dict(tool_info.params or {})
            for name in ("language", "observer", "localization", "max_content_chars"):
                params.pop(name, None)
            tool_class = _get_tool_class_by_name("deepseek_search")
            if tool_class is None:
                raise ValueError("DeepSeek Search is unavailable.")
            tool_class(**params)
        except (TypeError, ValueError):
            raise ValidationError("Invalid DeepSeek Search configuration; check the key and parameter ranges.") from None
        tool_info.params = params

    tool_info.params = prepare_tool_params(tool, tool_info.params)

    tool_instance = create_or_update_tool_by_tool_info(
        tool_info, tenant_id, user_id, version_no=version_no
    )
    return {"tool_instance": tool_instance}


async def init_tool_list_for_tenant(tenant_id: str, user_id: str):
    """
    Initialize tool list for a new tenant.
    This function scans and populates available tools from local, MCP, and LangChain sources.

    Args:
        tenant_id: Tenant ID for MCP tools (required for MCP tools)
        user_id: User ID for tracking who initiated the scan

    Returns:
        Dictionary containing initialization result with tool count
    """
    # Check if tools have already been initialized for this tenant
    if check_tool_list_initialized(tenant_id):
        logger.info(f"Tool list already initialized for tenant {tenant_id}, skipping")
        return {"status": "already_initialized", "message": "Tool list already exists"}

    logger.info(f"Initializing tool list for new tenant: {tenant_id}")
    await update_tool_list(tenant_id=tenant_id, user_id=user_id)
    return {"status": "success", "message": "Tool list initialized successfully"}


async def update_tool_list(tenant_id: str, user_id: str, *, refresh_openapi: bool = True):
    """
    Scan and gather all available tools from local, MCP, and outer API sources.
    Also refreshes dynamic outer API tools in MCP server.

    Args:
        tenant_id: Tenant ID for MCP tools (required for MCP tools)
        user_id: User ID for MCP tools (required for MCP tools)
        refresh_openapi: Skip a second refresh after a targeted registration.

    Returns:
        List of ToolInfo objects containing tool metadata
    """
    local_tools = get_local_tools()
    langchain_tools = get_langchain_tools()

    if refresh_openapi:
        _refresh_openapi_services_in_mcp(tenant_id)

    try:
        mcp_tools = await get_all_mcp_tools(tenant_id)
    except Exception as e:
        logger.error(f"failed to get all mcp tools, detail: {e}")
        # Don't block local/langchain tool update when MCP is unavailable.
        mcp_tools = []

    # Enabled MCP services are "intended to be available". Their tools keep their
    # previous availability even when this scan fails to reach them, so a transient
    # connection failure does not hide a healthy MCP's tools from the tool list.
    enabled_mcp_names = {
        str(record.get("mcp_name") or "")
        for record in get_mcp_records_by_tenant(tenant_id=tenant_id)
        if bool(record.get("enabled"))
    }
    # API-converted services are persisted separately from regular MCP records,
    # but their scanned tools use the shared ``outer-apis`` usage value. Keep
    # those tools available during a transient MCP scan failure as long as at
    # least one API service still exists for the tenant.
    try:
        if query_openapi_services_by_tenant(tenant_id):
            enabled_mcp_names.add("outer-apis")
    except Exception as exc:
        logger.warning(
            "Failed to check API-converted services for tenant %s: %s", tenant_id, exc
        )

    update_tool_table_from_scan_tool_list(
        tenant_id=tenant_id,
        user_id=user_id,
        tool_list=local_tools + mcp_tools + langchain_tools,
        enabled_mcp_names=enabled_mcp_names,
    )


async def list_all_tools(tenant_id: str, labels: Optional[List[str]] = None, user_id: Optional[str] = None, *, canonical_schema: bool = False):
    """
    List all tools for a given tenant, optionally filtered by labels (OR match).

    Args:
        tenant_id: Tenant ID
        labels: Optional labels to filter tools by (OR match)
        user_id: Optional caller. When given, every tool states whether the
            caller holds no grant for the MCP service it belongs to
    """
    if labels:
        tools_info = query_tools_by_labels(tenant_id, labels)
    else:
        tools_info = query_all_tools(tenant_id)

    from permission.resources.denylist import load_tool_denylist
    from management.services.skill.shared_tool import shared_catalog_tool_ids

    denylist = load_tool_denylist(tenant_id) if tools_info else None
    # Tools are annotated rather than filtered: a tool the caller cannot bind
    # may already be selected on an Agent and has to stay visible to be removed.
    without_grant = set()
    if user_id and tools_info:
        from management.services.mcp.access import mcp_tools_without_grant

        without_grant = mcp_tools_without_grant(tools_info, tenant_id, user_id)
    shared_ids = shared_catalog_tool_ids(
        tenant_id, [tool["tool_id"] for tool in tools_info if tool.get("source") == "local"],
    )
    updated_by_email_map = get_user_email_map(
        [tool.get("updated_by", "") for tool in tools_info]
    )

    # Read SDK parameter and input localization for local tools.
    local_tool_descriptions = get_local_tools_description_zh()

    # only return the fields needed
    formatted_tools = []
    for tool in tools_info:
        tool_name = tool.get("name")

        if tool_name in SYSTEM_MANAGED_TOOL_NAMES:
            continue

        tool = project_catalog_tool(tool, local_tool_descriptions)
        tool = project_knowledge_tool(tool, canonical=canonical_schema)

        formatted_tool = {
            "tool_id": tool.get("tool_id"),
            "name": tool_name,
            "origin_name": tool.get("origin_name"),
            "description": tool.get("description"),
            "description_zh": tool.get("description_zh"),
            "description_en": tool.get("description_en"),
            "source": tool.get("source"),
            "is_available": tool.get("is_available"),
            "create_time": tool.get("create_time"),
            "usage": tool.get("usage"),
            "params": tool.get("params", []),
            "inputs": tool["inputs"],
            "category": tool.get("category"),
            "labels": tool.get("labels", []),
            "blocked_by_denylist": denylist.blocks(tool_name, tool.get("tool_id")) if denylist else False,
            "mcp_grant_missing": tool.get("tool_id") in without_grant,
            "is_user_selectable": _get_user_selectability(
                tool_name,
                tool.get("is_user_selectable", True),
            ),
            "updated_by": tool.get("updated_by", ""),
            "updated_by_name": updated_by_email_map.get(tool.get("updated_by"), ""),
        }
        if tool["tool_id"] in shared_ids:
            formatted_tool["config_source"] = "tool"
        formatted_tools.append(formatted_tool)
    from management.services.identity.display import enrich_cas_usernames

    formatted_tools = enrich_cas_usernames(
        formatted_tools, {"updated_by_cas_username": "updated_by"}
    )
    attach_description_editable(formatted_tools, tenant_id, user_id)
    return formatted_tools


def load_last_tool_config_impl(tool_id: int, tenant_id: str, user_id: str, *, canonical_schema: bool = False):
    """
    Load the last tool configuration for a given tool ID
    """
    tool_instance = search_last_tool_instance_by_tool_id(tool_id, tenant_id, user_id)
    if tool_instance is None:
        raise ValueError(f"Tool configuration not found for tool ID: {tool_id}")
    from management.services.skill.shared_tool import project_tool_config

    params = tool_instance.get("params", {})
    projected = project_tool_config(tool_id, tenant_id, params)
    if projected is not None:
        params = projected[0]
    if canonical_schema:
        tool = _get_tool_record(tool_id) or {}
        if tool.get("source") == "local":
            return project_knowledge_params(knowledge_tool_name(tool.get("name"), tool.get("class_name")), params)
    return params


from management.services.mcp.openapi import (
    _refresh_openapi_services_in_mcp,
    delete_openapi_service,
    import_openapi_service,
    list_openapi_services,
)
from management.services.tool.discovery import (
    _build_tool_info_from_langchain,
    _create_mcp_transport,
    _extract_field_constraints,
    _get_user_selectability,
    _is_aidp_search_tool,
    _parse_kds_list,
    _resolve_aidp_snapshot,
    get_all_mcp_tools,
    get_langchain_tools,
    get_local_tools,
    get_tool_from_remote_mcp_server,
    python_type_to_json_schema,
    search_tool_info_impl,
)
from management.services.tool.validation import (
    _call_mcp_tool,
    _get_tool_class_by_name,
    _validate_langchain_tool,
    _validate_local_tool,
    _validate_mcp_tool_nexent,
    _validate_mcp_tool_remote,
    validate_tool_impl,
)


def replace_tool_labels(tool_id, tenant_id, labels, user_id):
    from management.services.identity.display import load_cas_identities

    if not update_tool_labels(tool_id, tenant_id, labels, user_id):
        return None
    return {
        "labels": labels,
        "updated_by_name": get_user_email_map([user_id]).get(user_id, ""),
        "updated_by_cas_username": load_cas_identities([user_id]).get(user_id, {}).get("cas_username"),
    }
