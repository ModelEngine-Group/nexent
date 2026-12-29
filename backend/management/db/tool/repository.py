# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging
import re
from typing import Dict, List, Optional, Sequence, Set

from sqlalchemy import cast, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from contracts.agent.tool import ToolSourceEnum, detect_tool_description_locale
from contracts.constants.constants import BUILTIN_LABEL_MAP
from infrastructure.rdb.orm import as_dict, filter_property
from infrastructure.rdb.agent_tool_records import merge_tool_definition
from infrastructure.rdb.client import get_db_session
from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from management.db.models import ToolInfo, ToolInstance
from tools.local.catalog import get_local_tools_description_zh


logger = logging.getLogger(__name__)


def _normalize_instance_knowledge_params(session, values):
    params = values.get("params") or {}
    if "index_names" not in params:
        return
    definition = session.get(ToolInfo, values["tool_id"])
    if definition is None or definition.source != "local":
        return
    from infrastructure.knowledge_tool_parameters import knowledge_tool_name, storage_knowledge_params

    canonical = knowledge_tool_name(definition.name, definition.class_name)
    values["params"] = storage_knowledge_params(canonical, params)


def create_tool(tool_info, version_no: int = 0):
    """
    Create ToolInstance in the database.
    Default version_no=0 creates the draft version.

    Args:
        tool_info: Dictionary containing tool information
        version_no: Version number. Default 0 = draft/editing state

    Returns:
        Created ToolInstance object
    """
    tool_info_dict = tool_info.copy()
    tool_info_dict.setdefault("version_no", version_no)

    with get_db_session() as session:
        # Create a new ToolInstance
        _normalize_instance_knowledge_params(session, tool_info_dict)
        new_tool_instance = ToolInstance(**filter_property(tool_info_dict, ToolInstance))
        session.add(new_tool_instance)


def create_or_update_tool_by_tool_info(
    tool_info,
    tenant_id: str,
    user_id: str,
    version_no: int = 0,
    allow_system: bool = False,
    *, db_session=None, is_skill_dependency_only: bool | None = None,
):
    """
    Create or update a ToolInstance in the database.
    Default version_no=0 operates on the draft version.

    Args:
        tool_info: Dictionary containing tool information
        tenant_id: Tenant ID for filtering, mandatory
        user_id: User ID for updating (will be set as the last updater)
        version_no: Version number to filter. Default 0 = draft/editing state

    Returns:
        Created or updated ToolInstance object
    """
    from management.db.agent.repository import is_system_agent

    if not allow_system and is_system_agent(tool_info.agent_id, tenant_id) is True:
        raise ValueError("System Agent is managed by the platform")

    tool_info_dict = tool_info.__dict__ | {"tenant_id": tenant_id, "user_id": user_id, "version_no": version_no}
    if is_skill_dependency_only is not None:
        tool_info_dict["is_skill_dependency_only"] = is_skill_dependency_only

    # Filter out null values from params to avoid saving nulls to database
    if "params" in tool_info_dict and tool_info_dict["params"] is not None:
        tool_info_dict["params"] = {k: v for k, v in tool_info_dict["params"].items() if v is not None}

    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        _normalize_instance_knowledge_params(session, tool_info_dict)
        # Query if there is an existing ToolInstance
        # Note: Do not filter by user_id to avoid creating duplicate instances
        # for the same agent_id and tool_id when different users save
        query = session.query(ToolInstance).filter(
            ToolInstance.tenant_id == tenant_id,
            ToolInstance.agent_id == tool_info_dict["agent_id"],
            ToolInstance.delete_flag != "Y",
            ToolInstance.tool_id == tool_info_dict["tool_id"],
            ToolInstance.version_no == version_no,
        )
        tool_instance = query.first()
        if not allow_system and version_no == 0 and tool_info_dict.get("enabled", True) and (
            tool_instance is None or not tool_instance.enabled
        ):
            from permission.authorization.tool_access import require_tool_allowed

            tool_name = session.scalar(select(ToolInfo.name).where(
                ToolInfo.tool_id == tool_info.tool_id,
                ToolInfo.delete_flag != "Y",
            ))
            require_tool_allowed(tenant_id, tool_name, tool_info.tool_id, session=session)
        if tool_instance:
            # Update the existing ToolInstance
            for key, value in tool_info_dict.items():
                if hasattr(tool_instance, key):
                    setattr(tool_instance, key, value)
        else:
            # Create a new ToolInstance
            new_tool_instance = ToolInstance(**filter_property(tool_info_dict, ToolInstance))
            session.add(new_tool_instance)
            session.flush()  # Flush to get the ID
            tool_instance = new_tool_instance
        return as_dict(tool_instance)


def query_tenant_tools_by_ids(tenant_id: str, tool_ids: list[int]) -> list[dict]:
    """Read only visible tenant tools with one bounded query."""
    if not tool_ids:
        return []
    with get_db_session() as session:
        tools = (
            session.query(ToolInfo)
            .filter(
                ToolInfo.author == tenant_id,
                ToolInfo.delete_flag != "Y",
                ToolInfo.tool_id.in_(tool_ids),
            )
            .all()
        )
        return [as_dict(tool) for tool in tools]


def query_all_tools(tenant_id: str):
    """
    Query ToolInfo in the database based on tenant_id and agent_id, optional user_id.
    Filter tools that belong to the specific tenant_id or have tenant_id as "tenant_id"
    :return: List of ToolInfo objects
    """
    with get_db_session() as session:
        query = session.query(ToolInfo).filter(ToolInfo.delete_flag != "Y", ToolInfo.author == tenant_id)

        tools = query.all()
        return [as_dict(tool) for tool in tools]


def query_tool_instances_by_id(agent_id: int, tool_id: int, tenant_id: str, version_no: int = 0):
    """
    Query ToolInstance in the database.
    Default version_no=0 queries the draft version.

    Args:
        agent_id: Agent ID for filtering, mandatory
        tool_id: Tool ID for filtering, mandatory
        tenant_id: Tenant ID for filtering, mandatory
        version_no: Version number to filter. Default 0 = draft/editing state

    Returns:
        ToolInstance object or None
    """
    with get_db_session() as session:
        query = session.query(ToolInstance).filter(
            ToolInstance.tenant_id == tenant_id,
            ToolInstance.agent_id == agent_id,
            ToolInstance.tool_id == tool_id,
            ToolInstance.version_no == version_no,
            ToolInstance.delete_flag != "Y",
        )
        tool_instance = query.first()
        if tool_instance:
            return as_dict(tool_instance)
        else:
            return None


def query_tools_by_ids(tool_id_list: List[int], *, include_deleted: bool = False):
    """Read active Tool definitions, including deleted rows for explicit bindings when requested."""
    with get_db_session() as session:
        query = session.query(ToolInfo).filter(ToolInfo.tool_id.in_(tool_id_list))
        if not include_deleted:
            query = query.filter(ToolInfo.delete_flag != "Y")
        return [as_dict(tool) for tool in query.all()]


def query_tools_by_source_and_usage(tenant_id: str, source: str, usage: str):
    """Query active tenant tools of a given source and usage (MCP service name)."""
    with get_db_session() as session:
        tools = (
            session.query(ToolInfo)
            .filter(
                ToolInfo.delete_flag != "Y",
                ToolInfo.author == tenant_id,
                ToolInfo.source == source,
                ToolInfo.usage == usage,
            )
            .all()
        )
        return [as_dict(tool) for tool in tools]


def query_tools_by_labels(tenant_id: str, labels: List[str]):
    """
    Query ToolInfo by labels using OR match (tool has ANY of the requested labels).

    Args:
        tenant_id: Tenant ID for filtering
        labels: List of label strings to filter by

    Returns:
        List of ToolInfo dicts matching any of the given labels
    """
    with get_db_session() as session:
        query = session.query(ToolInfo).filter(
            ToolInfo.delete_flag != "Y", ToolInfo.author == tenant_id, ToolInfo.labels.op("?|")(labels)
        )
        tools = query.all()
        return [as_dict(tool) for tool in tools]


def update_tool_labels(tool_id: int, tenant_id: str, labels: List[str], user_id: str) -> bool:
    """
    Update labels for a specific tool. Replaces all existing labels.

    Args:
        tool_id: Tool ID to update
        tenant_id: Tenant ID for access control
        labels: New list of label strings
        user_id: User performing the update

    Returns:
        True if updated, False if tool not found or access denied
    """
    with get_db_session() as session:
        tool = (
            session.query(ToolInfo)
            .filter(ToolInfo.tool_id == tool_id, ToolInfo.author == tenant_id, ToolInfo.delete_flag != "Y")
            .first()
        )
        if not tool:
            return False
        tool.labels = labels
        tool.updated_by = user_id
        session.flush()
        return True


def update_tool_localized_description(
    *, tool_id: int, tenant_id: str, locale: str, description: Optional[str], user_id: str
) -> bool:
    """Write one localized description column for an already-authorized tool."""
    column = {"zh": "description_zh", "en": "description_en"}.get(locale)
    if column is None:
        raise ValueError(f"Unsupported description locale: {locale}")
    with get_db_session() as session:
        tool = (
            session.query(ToolInfo)
            .filter(
                ToolInfo.tool_id == tool_id,
                ToolInfo.author == tenant_id,
                ToolInfo.delete_flag != "Y",
            )
            .first()
        )
        if not tool:
            return False
        setattr(tool, column, description)
        tool.updated_by = user_id
        session.flush()
        return True


def query_all_enabled_tool_instances(agent_id: int, tenant_id: str, version_no: int = 0):
    """
    Query enabled ToolInstance in the database.
    Default version_no=0 queries the draft version.

    Args:
        agent_id: Agent ID for filtering, mandatory
        tenant_id: Tenant ID for filtering, mandatory
        version_no: Version number to filter. Default 0 = draft/editing state

    Returns:
        List of ToolInstance objects
    """
    with get_db_session() as session:
        query = session.query(ToolInstance).filter(
            ToolInstance.tenant_id == tenant_id,
            ToolInstance.version_no == version_no,
            ToolInstance.delete_flag != "Y",
            ToolInstance.enabled,
            ToolInstance.agent_id == agent_id,
        )
        tools = query.all()
        return [as_dict(tool) for tool in tools]


def query_tool_instances_by_agent_id(agent_id: int, tenant_id: str, version_no: int = 0):
    """
    Query all ToolInstance for an agent (regardless of enabled status).
    Default version_no=0 queries the draft version.

    Args:
        agent_id: Agent ID for filtering, mandatory
        tenant_id: Tenant ID for filtering, mandatory
        version_no: Version number to filter. Default 0 = draft/editing state

    Returns:
        List of ToolInstance objects
    """
    with get_db_session() as session:
        query = session.query(ToolInstance).filter(
            ToolInstance.tenant_id == tenant_id,
            ToolInstance.agent_id == agent_id,
            ToolInstance.version_no == version_no,
            ToolInstance.delete_flag != "Y",
        )
        tools = query.all()
        return [as_dict(tool) for tool in tools]


def check_tool_list_initialized(tenant_id: str) -> bool:
    """
    Check if tool list has been initialized for the tenant.

    Args:
        tenant_id: Tenant ID to check

    Returns:
        True if tools have been initialized, False otherwise
    """
    with get_db_session() as session:
        # Check if any tools exist for this tenant
        count = session.query(ToolInfo).filter(ToolInfo.delete_flag != "Y", ToolInfo.author == tenant_id).count()
        return count > 0


def update_tool_table_from_scan_tool_list(
    tenant_id: str,
    user_id: str,
    tool_list: List[ToolInfo],
    enabled_mcp_names: Optional[set] = None,
):
    """
    scan all tools and update the tool table in PG database, remove the duplicate tools
    For MCP tools, use name&source&usage as unique key to allow same tool name from different MCP servers

    Args:
        tenant_id: Tenant ID
        user_id: User ID who triggered the scan
        tool_list: Tools successfully gathered during this scan
        enabled_mcp_names: Names of MCP services that are enabled. Tools belonging
            to these MCPs keep their previous availability when the MCP was
            unreachable during this scan — a single transient connection failure
            (e.g. a container still warming up) should not hide a healthy MCP's
            tools from the tool list. Only disabled/deleted MCPs get downgraded.
    """
    enabled_mcp_names = enabled_mcp_names or set()
    with get_db_session() as session:
        # get all existing tools (including complete information)
        existing_tools = (
            session.query(ToolInfo).filter(ToolInfo.delete_flag != "Y", ToolInfo.author == tenant_id).all()
        )
        local_seed_templates = {
            row.name: row
            for row in session.query(ToolInfo).filter(
                ToolInfo.delete_flag != "Y",
                ToolInfo.author == ASSET_OWNER_TENANT_ID,
                ToolInfo.source == ToolSourceEnum.LOCAL.value,
            ).all()
        }
        # Build existing_tool_dict with different keys for MCP vs non-MCP tools
        existing_tool_dict = {}
        for tool in existing_tools:
            if tool.source == ToolSourceEnum.MCP.value:
                # For MCP tools, use name + source + usage (MCP server name) as unique key
                key = f"{tool.name}&{tool.source}&{tool.usage or ''}"
            else:
                # For other tools, use name + source as unique key
                key = f"{tool.name}&{tool.source}"
            existing_tool_dict[key] = tool

        # Set tools to unavailable. Tools belonging to enabled MCPs keep their
        # previous availability so a transient fetch failure this scan does not
        # remove a healthy MCP's tools from the tool list.
        for tool in existing_tools:
            if tool.source == ToolSourceEnum.MCP.value and (tool.usage or "") in enabled_mcp_names:
                continue
            tool.is_available = False

        for tool in tool_list:
            filtered_tool_data = filter_property(tool.__dict__, ToolInfo)

            # check if the tool name is valid
            is_available = True if re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", tool.name) is not None else False

            # Build key for lookup - same logic as existing_tool_dict
            if tool.source == ToolSourceEnum.MCP.value:
                key = f"{tool.name}&{tool.source}&{tool.usage or ''}"
            else:
                key = f"{tool.name}&{tool.source}"

            if key in existing_tool_dict:
                # by tool name and source to update the existing tool
                existing_tool = existing_tool_dict[key]
                for key, value in filtered_tool_data.items():
                    # Preserve user-set labels; only overwrite if new labels are explicitly provided
                    if key == "labels" and not value:
                        continue
                    if key in {"description", "description_zh", "description_en"}:
                        continue
                    setattr(existing_tool, key, value)
                if tool.source == ToolSourceEnum.MCP.value:
                    _apply_mcp_scan_descriptions(existing_tool, filtered_tool_data.get("description"))
                elif tool.source == ToolSourceEnum.LOCAL.value:
                    _apply_local_scan_descriptions(existing_tool, local_seed_templates.get(tool.name))
                else:
                    existing_tool.description = filtered_tool_data.get("description")
                existing_tool.updated_by = user_id
                existing_tool.is_available = is_available
            else:
                # create new tool — apply built-in labels for fresh installs
                builtin_labels = BUILTIN_LABEL_MAP.get(tool.name, [])
                if builtin_labels:
                    filtered_tool_data["labels"] = builtin_labels
                if tool.source == ToolSourceEnum.MCP.value:
                    _set_new_mcp_descriptions(filtered_tool_data)
                elif tool.source == ToolSourceEnum.LOCAL.value:
                    template = local_seed_templates.get(tool.name)
                    filtered_tool_data["description"] = None
                    filtered_tool_data["description_zh"] = template.description_zh if template else None
                    filtered_tool_data["description_en"] = template.description_en if template else None
                filtered_tool_data.update(
                    {"created_by": user_id, "updated_by": user_id, "author": tenant_id, "is_available": is_available}
                )
                new_tool = ToolInfo(**filtered_tool_data)
                session.add(new_tool)
                if tool.name == "deepseek_search" and tool.source == ToolSourceEnum.LOCAL.value:
                    from management.db.tool.default_tags import initialize_search_tool_tags

                    session.flush()
                    initialize_search_tool_tags(session, tenant_id, new_tool.tool_id, user_id)
    logger.info("Updated tool table in PG database")


def _apply_mcp_scan_descriptions(tool: ToolInfo, protocol_description: Optional[str]) -> None:
    """Track protocol changes in ``description`` and fill missing locale columns."""
    text = (protocol_description or "").strip()
    if not text:
        return
    locale = detect_tool_description_locale(text)
    target = {"zh": "description_zh", "en": "description_en"}.get(locale)
    description = (tool.description or "").strip()
    if description:
        if description != text:
            tool.description = text
        return
    if tool.description is not None:
        # Drop whitespace-only legacy values so they cannot mask a valid locale fallback.
        tool.description = None
    locale_values = {
        value.strip()
        for value in (tool.description_zh, tool.description_en)
        if value and value.strip()
    }
    if text in locale_values:
        return
    if target is not None and not (getattr(tool, target) or "").strip():
        setattr(tool, target, text)
    else:
        tool.description = text


def _set_new_mcp_descriptions(values: Dict) -> None:
    text = (values.get("description") or "").strip()
    values["description"] = None
    values["description_zh"] = None
    values["description_en"] = None
    if not text:
        return
    locale = detect_tool_description_locale(text)
    if locale == "zh":
        values["description_zh"] = text
    elif locale == "en":
        values["description_en"] = text
    else:
        values["description"] = text


def _apply_local_scan_descriptions(tool: ToolInfo, template: Optional[ToolInfo]) -> None:
    """Keep DB descriptions authoritative for built-in local tools."""
    if template is None:
        return
    if not (tool.description_zh or "").strip() and (template.description_zh or "").strip():
        tool.description_zh = template.description_zh
    if not (tool.description_en or "").strip() and (template.description_en or "").strip():
        tool.description_en = template.description_en


def set_mcp_tools_unavailable(*, tenant_id: str, mcp_server_name: str, user_id: str) -> int:
    """
    Mark a deleted MCP server's tools unavailable and unbind them from agent drafts.

    Keeps tool rows and published agent snapshots in place. Draft tool
    instances are soft-deleted so users do not retain unusable bindings after
    the MCP server is removed.

    Args:
        tenant_id: Tenant ID (stored as ToolInfo.author)
        mcp_server_name: MCP server name (stored as ToolInfo.usage)
        user_id: User ID performing the deletion

    Returns:
        Number of tool records updated
    """
    with get_db_session() as session:
        tool_rows = (
            session.query(ToolInfo.tool_id)
            .filter(
                ToolInfo.delete_flag != "Y",
                ToolInfo.author == tenant_id,
                ToolInfo.source == ToolSourceEnum.MCP.value,
                ToolInfo.usage == mcp_server_name,
            )
            .all()
        )
        tool_ids = [row[0] for row in tool_rows]
        if not tool_ids:
            return 0

        updated = (
            session.query(ToolInfo)
            .filter(
                ToolInfo.tool_id.in_(tool_ids),
            )
            .update({"is_available": False, "updated_by": user_id})
        )

        session.query(ToolInstance).filter(
            ToolInstance.tenant_id == tenant_id,
            ToolInstance.tool_id.in_(tool_ids),
            ToolInstance.version_no == 0,
            ToolInstance.delete_flag != "Y",
        ).update(
            {
                ToolInstance.delete_flag: "Y",
                "updated_by": user_id,
            },
            synchronize_session=False,
        )
        return updated or 0


def add_tool_field(tool_info):
    with get_db_session() as session:
        tool = session.query(ToolInfo).filter(ToolInfo.tool_id == tool_info["tool_id"]).first()
        definition = as_dict(tool)
        definition["params"] = tool.params
        return merge_tool_definition(tool_info, definition, describe_local_tools=get_local_tools_description_zh)


def search_tools_for_sub_agent(agent_id, tenant_id, version_no: int = 0):
    """
    Query enabled tools for a sub-agent.
    Default version_no=0 queries the draft version.

    Args:
        agent_id: Agent ID
        tenant_id: Tenant ID
        version_no: Version number to filter. Default 0 = draft/editing state

    Returns:
        List of tool instance dictionaries
    """
    with get_db_session() as session:
        # query if there is an existing ToolInstance
        query = session.query(ToolInstance).filter(
            ToolInstance.agent_id == agent_id,
            ToolInstance.tenant_id.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
            ToolInstance.version_no == version_no,
            ToolInstance.delete_flag != "Y",
            ToolInstance.enabled,
        )

        tool_instances = query.all()
        tools_list = []
        for tool_instance in tool_instances:
            tool_instance_dict = as_dict(tool_instance)
            new_tool_instance_dict = add_tool_field(tool_instance_dict)

            tools_list.append(new_tool_instance_dict)
        return tools_list


def query_agent_tools_for_list(agent_ids: List[int], tenant_id: str):
    """Load draft tool instances and definitions for list availability in two reads."""
    if not agent_ids:
        return [], {}
    with get_db_session() as session:
        instances = session.query(ToolInstance).filter(
            ToolInstance.agent_id.in_(agent_ids),
            ToolInstance.tenant_id.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
            ToolInstance.version_no == 0,
            ToolInstance.delete_flag != "Y",
            ToolInstance.enabled,
        ).all()
        tool_ids = {row.tool_id for row in instances}
        definitions = session.query(ToolInfo).filter(ToolInfo.tool_id.in_(tool_ids)).all() if tool_ids else []
        return [as_dict(row) for row in instances], {row.tool_id: as_dict(row) for row in definitions}


def check_tool_is_available(tool_id_list: List[int]):
    """
    Check if the tool is available
    """
    with get_db_session() as session:
        tools = session.query(ToolInfo).filter(ToolInfo.tool_id.in_(tool_id_list), ToolInfo.delete_flag != "Y").all()
        return [tool.is_available for tool in tools]


def delete_tools_by_agent_id(
    agent_id,
    tenant_id,
    user_id,
    version_no: int = 0,
    allow_system: bool = False,
):
    """
    Delete all tool instances for an agent.
    Default version_no=0 deletes the draft version.

    Args:
        agent_id: Agent ID
        tenant_id: Tenant ID
        user_id: User ID
        version_no: Version number to filter. Default 0 = draft/editing state
    """
    from management.db.agent.repository import is_system_agent

    if not allow_system and is_system_agent(agent_id, tenant_id) is True:
        raise ValueError("System Agent is managed by the platform")
    with get_db_session() as session:
        session.query(ToolInstance).filter(
            ToolInstance.agent_id == agent_id,
            ToolInstance.tenant_id == tenant_id,
            ToolInstance.version_no == version_no,
        ).update({ToolInstance.delete_flag: "Y", "updated_by": user_id})


def search_last_tool_instance_by_tool_id(tool_id: int, tenant_id: str, user_id: str, version_no: int = 0):
    """
    Query the latest ToolInstance by tool_id.
    Default version_no=0 queries the draft version.

    Args:
        tool_id: Tool ID
        tenant_id: Tenant ID
        user_id: User ID
        version_no: Version number to filter. Default 0 = draft/editing state

    Returns:
        ToolInstance object or None
    """
    with get_db_session() as session:
        query = (
            session.query(ToolInstance)
            .filter(
                ToolInstance.tool_id == tool_id,
                ToolInstance.tenant_id == tenant_id,
                ToolInstance.user_id == user_id,
                ToolInstance.version_no == version_no,
                ToolInstance.delete_flag != "Y",
            )
            .order_by(ToolInstance.update_time.desc())
        )
        tool_instance = query.first()
        return as_dict(tool_instance) if tool_instance else None


def _query_knowledge_tool_instances(session: Session, param_name: str, resource_ids: Set[str]):
    """Select live tool configurations containing at least one requested ID."""
    tool_name = {"index_names": "knowledge_base_search", "kds_list": "aidp_search"}[param_name]
    return session.query(ToolInstance).join(
        ToolInfo, ToolInfo.tool_id == ToolInstance.tool_id,
    ).filter(
        ToolInfo.name == tool_name,
        ToolInfo.delete_flag != "Y",
        ToolInstance.delete_flag != "Y",
        or_(*(cast(ToolInstance.params[param_name], JSONB).contains([resource_id])
              for resource_id in sorted(resource_ids))),
    )


def query_tool_knowledge_references(
    session: Session, param_name: str, resource_ids: Set[str],
) -> List[Dict[str, int]]:
    """Return agent/version pairs whose tool configurations reference the IDs."""
    rows = _query_knowledge_tool_instances(session, param_name, resource_ids).with_entities(
        ToolInstance.agent_id, ToolInstance.version_no,
    ).distinct().all()
    return [{"agent_id": row.agent_id, "version_no": row.version_no} for row in rows]


def remove_tool_knowledge_references(
    session: Session, *, index_names: Sequence[str] = (), kds_ids: Sequence[str] = (),
) -> None:
    """Remove deleted IDs from draft and published tool configurations."""
    for param_name, ids in (("index_names", index_names), ("kds_list", kds_ids)):
        if not ids:
            continue
        deleted_ids = set(ids)
        for instance in _query_knowledge_tool_instances(session, param_name, deleted_ids).all():
            params = dict(instance.params)
            params[param_name] = [item for item in params[param_name] if item not in deleted_ids]
            instance.params = params
