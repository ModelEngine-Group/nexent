# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""AIDP knowledge graph endpoints.

The five kg_* reads and the unfiltered Graph/Triples/Query still use
placeholders. The other four Triples endpoints follow the 2026-11-20 contract.
"""

from __future__ import annotations

from typing import Final
from urllib.parse import quote


# NOTE: this marker is intentional and greppable. Do not remove it until every
# entry below has been replaced by an official AIDP graph endpoint.
TEMPORARY_AIDP_GRAPH_PATH: Final[dict[str, dict[str, str]]] = {
    "statistics": {
        "method": "POST",
        "path": "/kg_get_graph_statistics",
    },
    "subgraph": {
        "method": "POST",
        "path": "/kg_get_subgraph",
    },
    "nodes_query": {
        "method": "POST",
        "path": "/kg_get_nodes",
    },
    "nodes_search_by_name": {
        "method": "POST",
        "path": "/kg_get_entity_nodes_by_name",
    },
    "edges_query": {
        "method": "POST",
        "path": "/kg_get_edges",
    },
    "triples_query": {
        "method": "POST",
        "path": (
            "/KnowledgeBase/Tenants/{tenant_id}/KnowledgeBases/{kds_id}"
            "/Graph/Triples/Query"
        ),
    },
    "triples_add": {
        "method": "POST",
        "path": (
            "/KnowledgeBase/Tenants/{tenant_id}/KnowledgeBases/{kds_id}"
            "/Triples/Add"
        ),
    },
    "triples_delete": {
        "method": "POST",
        "path": (
            "/KnowledgeBase/Tenants/{tenant_id}/KnowledgeBases/{kds_id}"
            "/Triples/Delete"
        ),
    },
    "alias_mapping_update": {
        "method": "POST",
        "path": (
            "/KnowledgeBase/Tenants/{tenant_id}/KnowledgeBases/{kds_id}"
            "/Triples/AliasMappings"
        ),
    },
    "alias_mappings_query": {
        "method": "POST",
        "path": (
            "/KnowledgeBase/Tenants/{tenant_id}/KnowledgeBases/{kds_id}"
            "/Triples/AliasMappings/Query"
        ),
    },
}


def build_temporary_graph_request(
    operation: str,
    tenant_id: str,
    kds_id: str,
) -> tuple[str, str]:
    """Return ``(method, path)`` for one AIDP graph operation.

    Raises ``KeyError`` for an unknown operation so a typo fails at the call
    site instead of silently issuing a request against a guessed URL.
    """
    endpoint = TEMPORARY_AIDP_GRAPH_PATH[operation]
    path = endpoint["path"].format(
        tenant_id=quote(str(tenant_id), safe=""),
        kds_id=quote(str(kds_id), safe=""),
    )
    return endpoint["method"], path
