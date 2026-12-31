# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging
from typing import Any, Dict, List

from sqlalchemy import text

from infrastructure.system_configuration.runtime import get_config_snapshot
from contracts.errors.exceptions import McpNameConflictError, McpNotFoundError, TenantResourceLimitError
from infrastructure.rdb.orm import as_dict, filter_property
from infrastructure.rdb.client import get_db_session
from infrastructure.mcp_access import mcp_grant_summary, replace_mcp_grant, share_mcp_with_tenant
from management.db.models import McpRecord
from permission.authorization import grant_storage
from permission.authorization.grants import GrantScope, ResourceType

logger = logging.getLogger("remote_mcp_db")


def create_mcp_record(
    mcp_data: Dict[str, Any], tenant_id: str, user_id: str, grant_items: list | GrantScope | None = None,
    *, tenant_wide: bool = False,
) -> int:
    """
    Create new MCP record

    :param mcp_data: Dictionary containing MCP information
    :param tenant_id: Tenant ID
    :param user_id: User ID
    :param grant_items: Group grants written with the record; ``None`` leaves
        the grant table untouched
    :param tenant_wide: Give every user of the tenant edit access to the record,
        for platform-managed services; it wins over ``grant_items``
    :return: ID of the committed MCP record

    """
    allowed_fields = {
        "mcp_name",
        "mcp_server",
        "status",
        "container_id",
        "container_port",
        "authorization_token",
        "custom_headers",
        "ssl_verify",
        "source",
        "market_id",
        "registry_json",
        "config_json",
        "enabled",
        "tags",
        "description",
        "group_ids",
        "ingroup_permission",
        "shared_fields",
    }

    filtered_data = {k: v for k, v in mcp_data.items() if k in allowed_fields and v is not None}
    if grant_items is not None:
        # Access is decided from the grant table; the two columns keep a summary for older clients.
        filtered_data["group_ids"], filtered_data["ingroup_permission"] = mcp_grant_summary(grant_items)
    filtered_data.update(
        {"tenant_id": tenant_id, "user_id": user_id, "created_by": user_id, "updated_by": user_id, "delete_flag": "N"}
    )
    with get_db_session() as session:
        # Serialize the count-and-insert sequence per tenant.  Without the
        # advisory lock, concurrent requests could both observe a free slot
        # and exceed the hard tenant quota.
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": f"tenant-mcp-limit:{tenant_id}"},
        )
        mcp_count = (
            session.query(McpRecord)
            .filter(
                getattr(McpRecord, "tenant_id", None) == tenant_id,
                getattr(McpRecord, "delete_flag", None) != "Y",
            )
            .count()
        )
        mcp_count = mcp_count if isinstance(mcp_count, int) else 0
        limit = get_config_snapshot().get("MAX_MCP_SERVICES_PER_TENANT")
        if mcp_count >= limit:
            raise TenantResourceLimitError(
                f"MCP service tenant limit reached: maximum {limit} MCP services per tenant",
                resource="mcp_services",
                scope="tenant",
                limit=limit,
                current_count=mcp_count,
            )
        new_mcp = McpRecord(**filtered_data)
        session.add(new_mcp)
        session.flush()
        mcp_id = new_mcp.mcp_id
        if tenant_wide:
            # A platform-managed service keeps the access it had before grants existed.
            share_mcp_with_tenant(session, mcp_id=mcp_id, tenant_id=tenant_id, actor_id=user_id)
        elif grant_items is not None:
            replace_mcp_grant(session, mcp_id=mcp_id, tenant_id=tenant_id, actor_id=user_id, items=grant_items)
    return mcp_id


def _delete_grants(session, tenant_id: str, mcp_ids: list[int], user_id: str) -> None:
    """Remove the grants of deleted records in the transaction that deletes them."""
    for mcp_id in mcp_ids:
        grant_storage.delete(
            session, tenant_id=tenant_id, resource_type=ResourceType.MCP, resource_id=str(mcp_id),
            actor_id=user_id,
        )


def delete_mcp_record_by_name_and_url(mcp_name: str, mcp_server: str, tenant_id: str, user_id: str):
    """
    Delete MCP record by name and URL

    :param mcp_name: MCP name
    :param mcp_server: MCP server URL
    :param tenant_id: Tenant ID
    :param user_id: User ID
    """
    with get_db_session() as session:
        mcp_ids = [
            record.mcp_id for record in session.query(McpRecord).filter(
                McpRecord.mcp_name == mcp_name, McpRecord.mcp_server == mcp_server,
                McpRecord.tenant_id == tenant_id, McpRecord.delete_flag != "Y",
            ).all()
        ]
        session.query(McpRecord).filter(
            McpRecord.mcp_name == mcp_name,
            McpRecord.mcp_server == mcp_server,
            McpRecord.tenant_id == tenant_id,
            McpRecord.delete_flag != "Y",
        ).update({"delete_flag": "Y", "updated_by": user_id})
        _delete_grants(session, tenant_id, mcp_ids, user_id)


def delete_mcp_record_by_container_id(container_id: str, tenant_id: str, user_id: str):
    """
    Soft delete MCP record by container ID

    :param container_id: Docker container ID
    :param tenant_id: Tenant ID
    :param user_id: User ID
    """
    with get_db_session() as session:
        mcp_ids = [
            record.mcp_id for record in session.query(McpRecord).filter(
                McpRecord.container_id == container_id, McpRecord.tenant_id == tenant_id,
                McpRecord.delete_flag != "Y",
            ).all()
        ]
        session.query(McpRecord).filter(
            McpRecord.container_id == container_id, McpRecord.tenant_id == tenant_id, McpRecord.delete_flag != "Y"
        ).update({"delete_flag": "Y", "updated_by": user_id})
        _delete_grants(session, tenant_id, mcp_ids, user_id)


def update_mcp_status_by_name_and_url(mcp_name: str, mcp_server: str, tenant_id: str, user_id: str, status: bool):
    """
    Update the status of MCP record by name and URL
    :param mcp_name: MCP name
    :param mcp_server: MCP server URL
    :param tenant_id: Tenant ID
    :param status: New status (True/False)
    :param user_id: User ID
    """
    with get_db_session() as session:
        session.query(McpRecord).filter(
            McpRecord.mcp_name == mcp_name,
            McpRecord.mcp_server == mcp_server,
            McpRecord.tenant_id == tenant_id,
            McpRecord.delete_flag != "Y",
        ).update({"status": status, "updated_by": user_id})


def get_mcp_records_by_tenant(tenant_id: str) -> List[Dict[str, Any]]:
    """
    Get all MCP records for a tenant

    :param tenant_id: Tenant ID
    :return: List of MCP records
    """
    with get_db_session() as session:
        query = session.query(McpRecord).filter(McpRecord.tenant_id == tenant_id, McpRecord.delete_flag != "Y")

        mcp_records = query.order_by(McpRecord.create_time.desc()).all()

        return [as_dict(record) for record in mcp_records]


def get_mcp_records_by_container_port(container_port: int) -> List[Dict[str, Any]]:
    """
    Get enabled MCP records that already use the given container port.

    The lookup is global.
    """
    with get_db_session() as session:
        query = session.query(McpRecord).filter(
            McpRecord.container_port == container_port, McpRecord.delete_flag != "Y"
        )

        records = query.order_by(McpRecord.create_time.desc()).all()
        return [as_dict(record) for record in records]


def _sync_openapi_tool_names(session, record, name, registry_json, user_id):
    """Keep the ids of surviving tools and retire only this service's removed operations."""
    from mcpadapt.smolagents_adapter import _sanitize_function_name

    from contracts.monitoring.events import LOCAL_MCP_NAME
    from management.db.models import ToolInfo

    old = (record.registry_json or {}).get("_toolNames") or []
    current = registry_json["_toolNames"]
    if record.mcp_name == name and old == current:
        return
    # All API tools share one usage. A prefix match would also capture other services.
    operations = {f"{record.mcp_name}_{op}": op for op in old if isinstance(op, str)}
    if not operations:
        return
    tools = session.query(ToolInfo).filter(
        ToolInfo.author == record.tenant_id, ToolInfo.source == "mcp", ToolInfo.usage == LOCAL_MCP_NAME,
        ToolInfo.delete_flag != "Y", ToolInfo.origin_name.in_(operations.keys()),
    ).with_for_update().all()
    for tool in tools:
        operation = operations[tool.origin_name]
        if operation not in current:
            tool.is_available = False
        elif record.mcp_name != name:
            tool.origin_name = f"{name}_{operation}"
            tool.name = tool.class_name = _sanitize_function_name(tool.origin_name)
        else:
            continue
        tool.updated_by = user_id


def update_mcp_record_manage_fields_by_id(
    *,
    mcp_id: int,
    tenant_id: str,
    user_id: str,
    name: str | None,
    server_url: str | None,
    description: str | None,
    tags: List[str] | None,
    source: str | None,
    authorization_token: str | None,
    custom_headers: Dict[str, Any] | None,
    config_json: Dict[str, Any] | None,
    market_id: int | None,
    group_ids: str | None = None,
    ingroup_permission: str | None = None,
    shared_fields: dict | None = None,
    ssl_verify: bool | None = None,
    grant_items: list | GrantScope | None = None,
    registry_json: dict | None = None,
    expected_api_record: dict | None = None,
) -> None:
    """Update the manageable fields of one record.

    ``grant_items`` replaces the record's grants in the same transaction;
    ``None`` leaves the grants and the two summary columns untouched.
    """
    with get_db_session() as session:
        query = session.query(McpRecord).filter(
            McpRecord.mcp_id == mcp_id, McpRecord.tenant_id == tenant_id, McpRecord.delete_flag != "Y"
        )
        summary = None
        if grant_items is not None or expected_api_record is not None:
            # Lock before grant replacement. A concurrent delete or edit must abort registration.
            row = query.with_for_update().first()
            if row is None:
                if name is None or expected_api_record is not None:
                    raise McpNotFoundError("MCP record not found")
                return
            if expected_api_record is not None and any(
                getattr(row, key) != expected_api_record.get(key)
                for key in ("mcp_name", "mcp_server", "config_json", "custom_headers")
            ):
                raise McpNameConflictError("MCP service changed during update")
        if grant_items is not None:
            summary = replace_mcp_grant(
                session, mcp_id=mcp_id, tenant_id=tenant_id, actor_id=user_id, items=grant_items,
            )
        if name is None:
            # A grant-only request must never overwrite connection settings or credentials.
            if summary is None:
                raise ValueError("Missing MCP grant")
            query.update({"group_ids": summary[0], "ingroup_permission": summary[1], "updated_by": user_id})
            return
        update_data = {
            "mcp_name": name,
            "mcp_server": server_url,
            "description": description,
            "tags": tags or [],
            "source": source,
            "authorization_token": authorization_token,
            "custom_headers": custom_headers,
            "config_json": config_json,
            "market_id": market_id,
            "updated_by": user_id,
        }
        if registry_json is not None and expected_api_record is not None:
            _sync_openapi_tool_names(session, row, name, registry_json, user_id)
            update_data["registry_json"] = registry_json
        if group_ids is not None:
            update_data["group_ids"] = group_ids
        if ingroup_permission is not None:
            update_data["ingroup_permission"] = ingroup_permission
        if shared_fields is not None:
            update_data["shared_fields"] = shared_fields
        if ssl_verify is not None:
            update_data["ssl_verify"] = ssl_verify
        if summary is not None:
            update_data["group_ids"], update_data["ingroup_permission"] = summary
        query.update(update_data)


def update_mcp_record_market_id_by_id(
    *,
    mcp_id: int,
    tenant_id: str,
    user_id: str,
    market_id: int | None,
) -> None:
    with get_db_session() as session:
        session.query(McpRecord).filter(
            McpRecord.mcp_id == mcp_id, McpRecord.tenant_id == tenant_id, McpRecord.delete_flag != "Y"
        ).update({"market_id": market_id, "updated_by": user_id})


def clear_mcp_record_market_id(
    *,
    tenant_id: str,
    user_id: str,
    market_id: int,
) -> None:
    with get_db_session() as session:
        session.query(McpRecord).filter(
            McpRecord.tenant_id == tenant_id, McpRecord.market_id == market_id, McpRecord.delete_flag != "Y"
        ).update({"market_id": None, "updated_by": user_id})


def update_mcp_record_enabled_by_id(
    *,
    mcp_id: int,
    tenant_id: str,
    user_id: str,
    enabled: bool,
) -> None:
    with get_db_session() as session:
        session.query(McpRecord).filter(
            McpRecord.mcp_id == mcp_id, McpRecord.tenant_id == tenant_id, McpRecord.delete_flag != "Y"
        ).update({"enabled": enabled, "updated_by": user_id})


def update_mcp_record_status_by_id(
    *,
    mcp_id: int,
    tenant_id: str,
    user_id: str,
    status: bool,
) -> None:
    with get_db_session() as session:
        session.query(McpRecord).filter(
            McpRecord.mcp_id == mcp_id, McpRecord.tenant_id == tenant_id, McpRecord.delete_flag != "Y"
        ).update({"status": status, "updated_by": user_id})


def update_mcp_record_container_fields_by_id(
    *,
    mcp_id: int,
    tenant_id: str,
    user_id: str,
    container_id: str | None,
    container_port: int | None,
    mcp_server: str,
    status: bool | None,
) -> None:
    with get_db_session() as session:
        session.query(McpRecord).filter(
            McpRecord.mcp_id == mcp_id, McpRecord.tenant_id == tenant_id, McpRecord.delete_flag != "Y"
        ).update(
            {
                "container_id": container_id,
                "container_port": container_port,
                "mcp_server": mcp_server,
                "status": status,
                "updated_by": user_id,
            }
        )


def delete_mcp_record_by_id(
    *,
    mcp_id: int,
    tenant_id: str,
    user_id: str,
) -> None:
    with get_db_session() as session:
        session.query(McpRecord).filter(
            McpRecord.mcp_id == mcp_id, McpRecord.tenant_id == tenant_id, McpRecord.delete_flag != "Y"
        ).update({"delete_flag": "Y", "updated_by": user_id})
        _delete_grants(session, tenant_id, [mcp_id], user_id)


def get_mcp_server_by_name_and_tenant(mcp_name: str, tenant_id: str) -> str:
    """
    Get MCP server address by name and tenant ID

    :param mcp_name: MCP name
    :param tenant_id: Tenant ID
    :return: MCP server address, empty string if not found
    """
    with get_db_session() as session:
        mcp_record = (
            session.query(McpRecord)
            .filter(McpRecord.mcp_name == mcp_name, McpRecord.tenant_id == tenant_id, McpRecord.delete_flag != "Y")
            .first()
        )

        return mcp_record.mcp_server if mcp_record else ""


def get_mcp_authorization_token_by_name_and_url(mcp_name: str, mcp_server: str, tenant_id: str) -> str | None:
    """
    Get MCP authorization token by name, URL and tenant ID

    :param mcp_name: MCP name
    :param mcp_server: MCP server URL
    :param tenant_id: Tenant ID
    :return: Authorization token, None if not found
    """
    with get_db_session() as session:
        mcp_record = (
            session.query(McpRecord)
            .filter(
                McpRecord.mcp_name == mcp_name,
                McpRecord.mcp_server == mcp_server,
                McpRecord.tenant_id == tenant_id,
                McpRecord.delete_flag != "Y",
            )
            .first()
        )

        return mcp_record.authorization_token if mcp_record else None


def get_mcp_custom_headers_by_name_and_url(mcp_name: str, mcp_server: str, tenant_id: str) -> Dict[str, Any] | None:
    """
    Get MCP custom headers by name, URL and tenant ID

    :param mcp_name: MCP name
    :param mcp_server: MCP server URL
    :param tenant_id: Tenant ID
    :return: Custom headers dict, None if not found
    """
    with get_db_session() as session:
        mcp_record = (
            session.query(McpRecord)
            .filter(
                McpRecord.mcp_name == mcp_name,
                McpRecord.mcp_server == mcp_server,
                McpRecord.tenant_id == tenant_id,
                McpRecord.delete_flag != "Y",
            )
            .first()
        )

        return mcp_record.custom_headers if mcp_record else None


def get_mcp_ssl_verify_by_name_and_url(mcp_name: str, mcp_server: str, tenant_id: str) -> bool:
    """
    Get whether TLS certificate verification is enabled, by name, URL and tenant ID

    :param mcp_name: MCP name
    :param mcp_server: MCP server URL
    :param tenant_id: Tenant ID
    :return: ssl_verify flag, True if not found (fail-safe verification)
    """
    with get_db_session() as session:
        mcp_record = (
            session.query(McpRecord)
            .filter(
                McpRecord.mcp_name == mcp_name,
                McpRecord.mcp_server == mcp_server,
                McpRecord.tenant_id == tenant_id,
                McpRecord.delete_flag != "Y",
            )
            .first()
        )

        return bool(mcp_record.ssl_verify) if mcp_record else True


def update_mcp_record_by_name_and_url(update_data, tenant_id: str, user_id: str, status: bool = None):
    """
    Update MCP record by current name and URL

    :param update_data: MCPUpdateRequest containing current and new values
    :param tenant_id: Tenant ID
    :param user_id: User ID
    :param status: Optional status to update
    """
    update_fields = {
        "mcp_name": update_data.new_service_name,
        "mcp_server": update_data.new_mcp_url,
        "updated_by": user_id,
    }

    if status is not None:
        update_fields["status"] = status

    # Update authorization_token if provided
    if hasattr(update_data, "new_authorization_token"):
        update_fields["authorization_token"] = update_data.new_authorization_token

    # Update custom_headers if provided
    if hasattr(update_data, "custom_headers"):
        update_fields["custom_headers"] = update_data.custom_headers

    with get_db_session() as session:
        session.query(McpRecord).filter(
            McpRecord.mcp_name == update_data.current_service_name,
            McpRecord.mcp_server == update_data.current_mcp_url,
            McpRecord.tenant_id == tenant_id,
            McpRecord.delete_flag != "Y",
        ).update(update_fields)


def check_mcp_name_exists(mcp_name: str, tenant_id: str) -> bool:
    """
    Check if MCP name already exists for a tenant

    :param mcp_name: MCP name
    :param tenant_id: Tenant ID
    :return: True if name exists, False otherwise
    """
    with get_db_session() as session:
        mcp_record = (
            session.query(McpRecord)
            .filter(McpRecord.mcp_name == mcp_name, McpRecord.tenant_id == tenant_id, McpRecord.delete_flag != "Y")
            .first()
        )
        return mcp_record is not None


def check_enabled_mcp_name_exists(mcp_name: str, tenant_id: str) -> bool:
    """
    Check if enabled MCP name already exists for a tenant.

    Only enabled records participate in conflict checks for runtime container startup.

    :param mcp_name: MCP name
    :param tenant_id: Tenant ID
    :return: True if enabled name exists, False otherwise
    """
    with get_db_session() as session:
        mcp_record = (
            session.query(McpRecord)
            .filter(
                McpRecord.mcp_name == mcp_name,
                McpRecord.tenant_id == tenant_id,
                McpRecord.delete_flag != "Y",
                McpRecord.enabled.is_(True),
            )
            .first()
        )
        return mcp_record is not None


def get_mcp_record_by_id_and_tenant(mcp_id: int, tenant_id: str) -> Dict[str, Any] | None:
    """
    Get MCP record by ID and tenant ID

    :param mcp_id: MCP record ID
    :param tenant_id: Tenant ID
    :return: MCP record as dictionary, or None if not found
    """
    with get_db_session() as session:
        mcp_record = (
            session.query(McpRecord)
            .filter(McpRecord.mcp_id == mcp_id, McpRecord.tenant_id == tenant_id, McpRecord.delete_flag != "Y")
            .first()
        )

        return as_dict(mcp_record) if mcp_record else None


def update_mcp_record_registry_json_by_id(
    *,
    mcp_id: int,
    tenant_id: str,
    user_id: str,
    registry_json: dict,
) -> None:
    """Update the registry_json field on an MCP record (e.g. to persist refreshed tool names)."""
    with get_db_session() as session:
        session.query(McpRecord).filter(
            McpRecord.mcp_id == mcp_id, McpRecord.tenant_id == tenant_id, McpRecord.delete_flag != "Y"
        ).update(
            {
                "registry_json": registry_json,
                "updated_by": user_id,
            }
        )
