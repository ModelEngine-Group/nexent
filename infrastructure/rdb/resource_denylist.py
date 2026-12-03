# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read the global and tenant policy without access to policy editing."""

from sqlalchemy import func, select

from infrastructure.rdb.mcp_execution_records import McpRecord, ToolInfo
from infrastructure.rdb.tenant_config_record import TenantConfig
from infrastructure.system_configuration.models import (
    RESOURCE_DENYLIST_KEY,
    SystemConfiguration,
)


def _global_config_query(column):
    return select(column).where(
        SystemConfiguration.configuration_key == RESOURCE_DENYLIST_KEY,
        SystemConfiguration.delete_flag == "N",
    )


def _tenant_config_query(column, tenant_id):
    return select(column).where(
        TenantConfig.tenant_id == tenant_id,
        TenantConfig.config_key == RESOURCE_DENYLIST_KEY,
        TenantConfig.user_id.is_(None),
        TenantConfig.delete_flag == "N",
    )


def policy_values(session, tenant_id):
    """Read both rule sets from the same database snapshot."""
    global_value = _global_config_query(SystemConfiguration.configuration_value).scalar_subquery()
    tenant_value = _tenant_config_query(func.coalesce(TenantConfig.config_value, ""), tenant_id).scalar_subquery()
    return session.execute(select(global_value, tenant_value)).one()


def blocked_mcp_tool_ids(session, tenant_id, global_names, mcp_ids):
    """Resolve service policies to this tenant's current tool definitions on every read."""
    names = set(global_names)
    if mcp_ids:
        names.update(session.scalars(select(McpRecord.mcp_name).where(
            McpRecord.mcp_id.in_(mcp_ids), McpRecord.tenant_id == tenant_id,
            McpRecord.delete_flag == "N",
        )).all())
    if not names:
        return set()
    return set(session.scalars(select(ToolInfo.tool_id).where(
        ToolInfo.author == tenant_id, ToolInfo.source == "mcp", ToolInfo.usage.in_(names),
        ToolInfo.delete_flag == "N",
    )).all())
