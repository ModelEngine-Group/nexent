# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""TEMPORARY_AIDP_GRAPH_PATH — placeholder AIDP knowledge-graph endpoints.

The upstream interface record dated 2026-11-12 lists graph operations only as
short paths (``/add_triples``) or internal ``kg_*`` function names. AIDP has not
published the externally callable full URLs yet, so development is unblocked
with the temporary paths below.

Every entry is a placeholder, not an observed contract:

* ``TEMPORARY_AIDP_GRAPH_PATH`` is the single route map for these operations.
  UI and service modules must build graph URLs through
  :func:`build_temporary_graph_request` and never hardcode them.
* When AIDP publishes the official URLs, replace the mapping here only; the
  request/response bodies follow the documented operation semantics and must
  not be reshaped to fit a guessed URL.
* Nothing in this module proves a real AIDP integration. Mock verification and
  real-AIDP verification are reported separately.

The temporary paths for the five read operations mirror the 2026-11-20
contract endpoint names. That contract fixes the request/response fields; only
the externally callable URL remains to be replaced when AIDP publishes it.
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
            "/Graph/Triples/Add"
        ),
    },
    "triples_delete": {
        "method": "POST",
        "path": (
            "/KnowledgeBase/Tenants/{tenant_id}/KnowledgeBases/{kds_id}"
            "/Graph/Triples/Delete"
        ),
    },
    "alias_mapping_update": {
        "method": "POST",
        "path": (
            "/KnowledgeBase/Tenants/{tenant_id}/KnowledgeBases/{kds_id}"
            "/Graph/AliasMappings/Update"
        ),
    },
    "alias_mappings_query": {
        "method": "POST",
        "path": (
            "/KnowledgeBase/Tenants/{tenant_id}/KnowledgeBases/{kds_id}"
            "/Graph/AliasMappings/Query"
        ),
    },
}


def build_temporary_graph_request(
    operation: str,
    tenant_id: str,
    kds_id: str,
) -> tuple[str, str]:
    """Return ``(method, path)`` for one temporary AIDP graph operation.

    Raises ``KeyError`` for an unknown operation so a typo fails at the call
    site instead of silently issuing a request against a guessed URL.
    """
    endpoint = TEMPORARY_AIDP_GRAPH_PATH[operation]
    path = endpoint["path"].format(
        tenant_id=quote(str(tenant_id), safe=""),
        kds_id=quote(str(kds_id), safe=""),
    )
    return endpoint["method"], path
