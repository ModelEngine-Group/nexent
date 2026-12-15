# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Build the tenant MCP monitoring catalog from Runtime-accessible records."""

import logging

from contracts.constants import environment
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from infrastructure.mcp_execution import get_tenant_local_mcp_server
from infrastructure.monitoring.catalog import (
    converted_tool_names_from_services,
    select_run_monitoring_catalog,
)
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.mcp_execution_records import McpRecord

logger = logging.getLogger(__name__)


def prepare_runtime_monitoring_catalog(tenant_id: str) -> list[dict] | None:
    if not environment.OPS_MONITORING_ENABLED:
        return None
    local_url = get_tenant_local_mcp_server(tenant_id) if environment.LOCAL_MCP_SERVER else None
    server = McpRecord
    try:
        with get_db_session() as session:
            records = [dict(row) for row in session.execute(select(
                server.mcp_server.label("remote_mcp_server"), server.mcp_name.label("remote_mcp_server_name"),
                server.status, server.mcp_id, server.container_id, server.config_json,
            ).where(server.tenant_id == tenant_id, server.delete_flag != "Y")
                .order_by(server.create_time.desc())).mappings()]
    except SQLAlchemyError as exc:
        logger.warning("event=monitoring_catalog_record_lookup_failed error=%s", type(exc).__name__)
        records = []
    converted = set()
    if local_url:
        try:
            with get_db_session() as session:
                rows = session.execute(text("""
                    SELECT openapi_json
                    FROM nexent.ag_outer_api_services
                    WHERE tenant_id = :tenant_id AND delete_flag <> 'Y' AND is_available IS TRUE
                """), {"tenant_id": tenant_id}).mappings()
                converted = converted_tool_names_from_services([dict(row) for row in rows])
        except SQLAlchemyError as exc:
            logger.warning("event=monitoring_catalog_openapi_lookup_failed error=%s", type(exc).__name__)
    urls = [record["remote_mcp_server"] for record in records if record["remote_mcp_server"]]
    if local_url and local_url not in urls:
        urls.append(local_url)
    return select_run_monitoring_catalog(records, urls, local_url, converted)
