# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""AIDP graph endpoints."""

from __future__ import annotations

from typing import Final
from urllib.parse import quote


_KB_PATH = "/KnowledgeBase/Tenants/{tenant_id}/KnowledgeBases/{kds_id}"
AIDP_GRAPH_PATHS: Final[dict[str, str]] = {
    "statistics": "KnowledgeGraph/Statistics",
    "subgraph": "KnowledgeGraph/Subgraph",
    "nodes_query": "KnowledgeGraph/Nodes",
    "nodes_search_by_name": "KnowledgeGraph/EntityNodes",
    "edges_query": "KnowledgeGraph/Edges",
    "triples_add": "Triples/Add",
    "triples_delete": "Triples/Delete",
    "alias_mapping_update": "Triples/AliasMappings",
    "alias_mappings_query": "Triples/AliasMappings/Query",
}


def build_graph_request(
    operation: str,
    tenant_id: str,
    kds_id: str,
) -> tuple[str, str]:
    """Return ``(method, path)`` for one AIDP graph operation.

    Raises ``KeyError`` for an unknown operation so a typo fails at the call
    site instead of silently issuing a request against a guessed URL.
    """
    path = _KB_PATH.format(
        tenant_id=quote(str(tenant_id), safe=""),
        kds_id=quote(str(kds_id), safe=""),
    )
    return "POST", f"{path}/{AIDP_GRAPH_PATHS[operation]}"
