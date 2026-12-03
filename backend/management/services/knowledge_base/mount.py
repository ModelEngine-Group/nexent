# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Request-local knowledge tool binding for Management callers."""

from contracts.constants.environment import ENABLE_AIDP_KNOWLEDGE
from infrastructure.agent_knowledge_scope import mount_knowledge_records as _mount_knowledge_records
from infrastructure.agent_knowledge_scope import MANAGED_CLASSES as MANAGED_CLASSES
from management.db.tool.repository import query_all_tools


def mount_knowledge_records(records, scope, tenant_id):
    def read_catalog_tool(tenant, kind):
        return next((tool for tool in query_all_tools(tenant)
                     if tool.get("class_name") == kind and tool.get("is_available") is True), None)

    return _mount_knowledge_records(
        records, scope, tenant_id, aidp_enabled=ENABLE_AIDP_KNOWLEDGE, read_catalog_tool=read_catalog_tool,
    )
