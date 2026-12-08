# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Recommend authorized knowledge metadata without changing Agent bindings."""

from typing import Any

from infrastructure.nl2agent_binding_facts import selection_values as selection_values
from infrastructure.nl2agent_knowledge_ranking import (
    aidp_knowledge_metadata,
)
from infrastructure.nl2agent_knowledge_ranking import (
    merge_selection as merge_selection,
)
from infrastructure.nl2agent_knowledge_ranking import (
    rank_knowledge as rank_knowledge,
)


def load_visible_knowledge(
    tool_name: str, *, user_id: str, tenant_id: str
) -> list[dict[str, Any]]:
    """Reuse permission-scoped provider catalogs; return inert metadata only."""
    if tool_name == "aidp_search":
        from management.services.knowledge_base.scope import (
            _resolve_aidp_access_snapshot,
        )

        snapshot = _resolve_aidp_access_snapshot(user_id, tenant_id)
        return aidp_knowledge_metadata(snapshot.accessible_rows)

    from contracts.constants.constants import ASSET_OWNER_TENANT_ID
    from management.db.knowledge_base.repository import (
        get_knowledge_metadata_by_index_names,
    )
    from management.services.knowledge_base.common import get_vector_db_core
    from management.services.knowledge_base.service import ElasticSearchService

    core = get_vector_db_core()
    indices = set()
    for scope_tenant in dict.fromkeys([tenant_id, ASSET_OWNER_TENANT_ID]):
        visible = ElasticSearchService.list_indices(
            user_id=user_id,
            target_tenant_id=scope_tenant,
            include_stats=False,
            vdb_core=core,
        )
        indices.update(visible.get("indices") or [])
    records = get_knowledge_metadata_by_index_names(list(indices)) if indices else []
    return [
        {
            "id": str(row["knowledge_id"]),
            "binding_value": row["index_name"],
            "name": row.get("knowledge_name") or row["index_name"],
            "description": row.get("description") or "",
            "summary": row.get("knowledge_describe") or row.get("summary") or "",
            "embedding_model_id": row.get("embedding_model_id"),
            "is_multimodal": row.get("is_multimodal"),
        }
        for row in records
        if row.get("index_name") in indices and row.get("knowledge_id") is not None
    ]
