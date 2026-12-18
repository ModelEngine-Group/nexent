# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve Creator knowledge metadata directly against the authorized providers."""

from collections import Counter

from contracts.constants import environment
from permission.authorization.dac import resolve_knowledge_permissions

from agent_execution.preparation.knowledge_scope import resolve_aidp_access_snapshot
from agent_execution.nl2agent.knowledge_ranking import aidp_knowledge_metadata
from infrastructure.rdb.knowledge_search_records import (
    read_knowledge_search_actor,
    read_knowledge_search_records,
)
from infrastructure.vdb.client import create_elasticsearch_core


def load_visible_knowledge(tool_name: str, user_id: str, tenant_id: str) -> list[dict]:
    if tool_name == "aidp_search":
        snapshot = resolve_aidp_access_snapshot(user_id, tenant_id)
        return aidp_knowledge_metadata(snapshot.accessible_rows)

    membership, groups = read_knowledge_search_actor(user_id, tenant_id)
    if not membership or membership.get("tenant_id") != tenant_id:
        return []
    core = create_elasticsearch_core(host=environment.ES_HOST, api_key=environment.ES_API_KEY)
    try:
        index_names = core.get_user_indices()
    finally:
        core.client.close()
    rows = read_knowledge_search_records(tenant_id, index_names)
    index_counts = Counter(row["index_name"] for row in rows)
    records = [
        row for row in rows
        if row["knowledge_sources"] != "datamate" and index_counts[row["index_name"]] == 1
    ]
    permissions = resolve_knowledge_permissions(
        records, user_id, tenant_id, membership, groups, speed_mode=environment.IS_SPEED_MODE,
    )
    return [
        {
            "id": str(row["knowledge_id"]),
            "binding_value": row["index_name"],
            "name": row["knowledge_name"] or row["index_name"],
            "description": row["knowledge_describe"] or "",
            "summary": "",
            "embedding_model_id": row["embedding_model_id"],
            "is_multimodal": None,
        }
        for row in records if permissions.get(row["index_name"]) and row["knowledge_id"] is not None
    ]
