# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management operations that coordinate AIDP HTTP and local bindings."""

import logging

from infrastructure.rdb.client import get_db_session

from contracts.constants.environment import AIDP_API_KEY, AIDP_SERVER_URL
from ext_components.aidp.database.aidp_permission_db import soft_delete_permission
from ext_components.aidp.services import aidp_service
from ext_components.aidp.services.aidp_access_service import (
    invalidate_aidp_catalog_cache,
    invalidate_aidp_doc_count_cache,
    invalidate_aidp_kb_detail_cache,
)
from management.db.agent.repository import query_knowledge_binding_agents
from management.db.conversation.repository import remove_conversation_knowledge_bindings
from management.db.tool.repository import remove_tool_knowledge_references


logger = logging.getLogger(__name__)


def get_bound_agents(kds_ids: list[str], *, tenant_id: str) -> dict:
    return {"agents": query_knowledge_binding_agents(kds_ids=kds_ids, tenant_id=tenant_id)}


def list_existing_aidp_kb_names() -> dict[str, str | None]:
    """Read knowledge base IDs and names from the upstream deletion preview catalog."""
    catalog = aidp_service.fetch_all_aidp_knowledge_bases_impl(AIDP_SERVER_URL, AIDP_API_KEY)
    return {
        row["kds_id"]: row.get("kds_name") or row.get("name")
        for row in catalog["value"]
        if isinstance(row, dict) and row.get("kds_id") is not None
    }


def delete_aidp_kb_impl(
    server_url: str, api_key: str, kds_id: str, *, keep_agent_references: bool = False,
) -> bool:
    """Clean up bindings after a successful or already-absent upstream deletion."""
    deleted = aidp_service.delete_aidp_kb_impl(server_url, api_key, kds_id)
    if deleted:
        try:
            with get_db_session() as session:
                if not keep_agent_references:
                    remove_tool_knowledge_references(session, kds_ids=[kds_id])
                remove_conversation_knowledge_bindings(session, kds_ids=[kds_id])
        except Exception as exc:  # Binding cleanup must not hide a successful upstream deletion.
            logger.warning("Failed to clean up bindings for deleted AIDP knowledge base '%s': %s", kds_id, exc)
    return deleted


def delete_personal_aidp_kb(tenant_id: str, kds_id: str, actor_id: str) -> bool:
    """Delete an ungranted AIDP knowledge base after removing its owner."""
    from management.services.tag.library import TagManagementService

    if not delete_aidp_kb_impl(AIDP_SERVER_URL, AIDP_API_KEY, kds_id, keep_agent_references=True):
        return False
    soft_delete_permission(kb_id=kds_id, tenant_id=tenant_id, updated_by=actor_id)
    invalidate_aidp_catalog_cache(AIDP_SERVER_URL, AIDP_API_KEY)
    invalidate_aidp_kb_detail_cache(AIDP_SERVER_URL, AIDP_API_KEY, kds_id)
    invalidate_aidp_doc_count_cache(AIDP_SERVER_URL, AIDP_API_KEY, kds_id)
    TagManagementService.cleanup_document_assignments_for_knowledge_base(tenant_id, "aidp", kds_id, actor_id)
    return True
