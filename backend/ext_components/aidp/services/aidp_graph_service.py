# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""AIDP knowledge-graph service.

All graph HTTP paths come from :mod:`ext_components.aidp.consts.aidp_graph_paths`.
The 2026-11-20 contract fixes the request and response fields for the five read
operations; only the externally callable URL remains a temporary placeholder
(``TEMPORARY_AIDP_GRAPH_PATH``). Responses use the documented shared envelope
``{success, error_code, error_msg, data}`` and are normalized into one stable
shape for the frontend:

* sub-graph: ``{nodes, edges, total_edge_count}``; edges use source/target
* node queries: ``{nodes, total_count}``; business fields live in ``attrs``
* edge queries: ``{nodes, edges, total_edge_count}``; rows use head/edge/tail
* node search: ``{nodes}`` with a per-node ``score``
* statistics: ``{total_node_count, total_edge_count, node_statistics,
  edge_statistics}``
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List
from urllib.parse import urljoin

import httpx
from nexent.utils.http_client_manager import http_client_manager

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from ext_components.aidp.consts.aidp_graph_paths import (
    build_temporary_graph_request,
)
from ext_components.aidp.services.aidp_service import (
    _AIDP_READ_TIMEOUT_SECONDS,
    _raise_aidp_http_error,
    _request_with_retry,
    _resolve_tenant_id,
    _validate_params,
)


logger = logging.getLogger("aidp_graph_service")

# AIDP caps one triple batch at 1500 for an existing graph and 3000 for an empty
# one. Nexent cannot tell those states apart before writing, so it always
# applies the stricter cap and reports it to the user.
MAX_TRIPLES_PER_BATCH = 1500
MAX_SUBGRAPH_NODE_IDS = 100
MAX_EDGES_LIMIT = 1000
MAX_PAGE_OFFSET = 100000
MAX_PAGE_LIMIT = 1000

_NODE_ID_KEYS = ("node_id", "id", "entity_id", "nodeId")
_NODE_NAME_KEYS = ("name", "node_name", "term", "label", "nodeName", "title")
_NODE_TYPE_KEYS = ("node_type", "type", "nodeType")
_EDGE_ID_KEYS = ("edge_id", "id", "edgeId")
_EDGE_RELATION_KEYS = ("relation", "edge_type", "label", "type", "relation_type")
_EDGE_SOURCE_KEYS = ("source", "head_id", "head_node_id", "from", "source_id")
_EDGE_TARGET_KEYS = ("target", "tail_id", "tail_node_id", "to", "target_id")

_GRAPH_LIST_KEYS = ("edges", "nodes", "items", "value", "result", "records", "list")
_GRAPH_DATA_KEYS = ("data", "value", "result")


def _first_non_blank(raw: Dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = raw.get(key)
        if value is None or value == "" or value is False:
            continue
        if isinstance(value, str):
            text = value.strip()
            if text:
                return text
            continue
        return value
    return None


def _graph_kds_id(kds_id: str) -> Any:
    """Coerce a numeric knowledge-base id to int for graph request bodies.

    The graph interface records ``kds_id`` as an int, while Nexent keeps KB ids
    as strings. Numeric ids are converted so the documented body shape is met;
    non-numeric ids (used by the local mock) are passed through unchanged. The
    real contract still has to confirm whether int is mandatory.
    """
    text = str(kds_id).strip()
    return int(text) if text.isdigit() else text


def _unwrap_graph_envelope(payload: Any, operation: str) -> Any:
    """Return ``data`` from the documented AIDP envelope or raise a domain error.

    AIDP reports business failures as HTTP 200 with ``success=false`` and a
    non-zero ``error_code``; mapping them here keeps the frontend from treating
    an error body as an empty graph.
    """
    if not isinstance(payload, dict):
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"AIDP graph {operation} returned a non-object payload",
        )
    error_code = payload.get("error_code")
    failed = payload.get("success") is False
    if isinstance(error_code, int) and error_code != 0:
        failed = True
    if failed:
        message = str(
            payload.get("error_msg")
            or payload.get("message")
            or f"AIDP graph {operation} failed"
        )
        raise AppException(
            ErrorCode.AIDP_SERVICE_ERROR,
            message,
            details={
                "upstream_error_code": error_code,
                "upstream_operation": operation,
            },
        )
    if "data" in payload:
        return payload["data"]
    return payload


def _graph_request(
    server_url: str,
    api_key: str,
    operation: str,
    kds_id: str,
    payload: Dict[str, Any] | None = None,
) -> Any:
    """Send one graph request to its configured path and unwrap its data.

    The AIDP tenant is deployment configuration (``AIDP_TENANT_ID``), not the
    Nexent tenant that owns the permission row; the two identifiers are used at
    different boundaries and must not be substituted for each other.
    """
    normalized_url = _validate_params(server_url, api_key)
    method, path = build_temporary_graph_request(
        operation, _resolve_tenant_id(), kds_id
    )
    url = urljoin(f"{normalized_url}/", path.lstrip("/"))
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    logger.info("Calling AIDP graph endpoint (%s) %s", operation, url)

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=_AIDP_READ_TIMEOUT_SECONDS,
            verify_ssl=False,
        )
        if method == "GET":
            response = _request_with_retry(
                lambda: client.get(url, headers=headers),
                context=f"graph-{operation}",
            )
        elif operation in {"triples_add", "triples_delete", "alias_mapping_update"}:
            # A timed-out mutation may have committed upstream already.
            response = client.post(url, headers=headers, json=payload)
        else:
            response = _request_with_retry(
                lambda: client.post(url, headers=headers, json=payload or {}),
                context=f"graph-{operation}",
            )
        response.raise_for_status()
        result = response.json()
    except httpx.RequestError as exc:
        logger.exception("AIDP graph %s request failed", operation)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP graph {operation} request failed: {exc!s}",
        )
    except httpx.HTTPStatusError as exc:
        _raise_aidp_http_error(exc, f"graph {operation}")
    except ValueError as exc:
        logger.exception("Failed to parse AIDP graph %s response", operation)
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"Failed to parse AIDP graph {operation} response: {exc!s}",
        )

    return _unwrap_graph_envelope(result, operation)


def _iterate_records(payload: Any, preferred_key: str | None = None) -> List[Any]:
    """Extract a record list from a list payload or a known wrapper object."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        keys = (preferred_key,) if preferred_key else ()
        for key in keys + _GRAPH_LIST_KEYS + _GRAPH_DATA_KEYS:
            candidate = payload.get(key)
            if isinstance(candidate, list):
                return candidate
            if isinstance(candidate, dict):
                nested = _iterate_records(candidate, preferred_key)
                if nested:
                    return nested
    return []


def _normalize_node(raw: Any, fallback_id: str | None = None) -> Dict[str, Any] | None:
    """Map an AIDP node record to ``{id, name, type, properties}``.

    The 2026-11-20 contract wraps business attributes in ``attrs`` and also puts
    ``score`` beside the node for name search. Both are flattened into
    ``properties`` so the canvas can render actual fields without guessing.
    """
    if isinstance(raw, str):
        raw = {"id": raw}
    if not isinstance(raw, dict):
        return None
    attrs = raw.get("attrs") if isinstance(raw.get("attrs"), dict) else {}
    node_id = (
        _first_non_blank(raw, _NODE_ID_KEYS)
        or _first_non_blank(attrs, _NODE_ID_KEYS)
        or fallback_id
    )
    if node_id is None:
        return None
    name = (
        _first_non_blank(raw, _NODE_NAME_KEYS)
        or _first_non_blank(attrs, _NODE_NAME_KEYS)
        or str(node_id)
    )
    node_type = (
        _first_non_blank(raw, _NODE_TYPE_KEYS)
        or _first_non_blank(attrs, _NODE_TYPE_KEYS)
        or "unknown"
    )
    used = set(_NODE_ID_KEYS + _NODE_NAME_KEYS + _NODE_TYPE_KEYS) | {"attrs"}
    properties = {
        key: value
        for key, value in attrs.items()
        if key not in _NODE_ID_KEYS
        and key not in _NODE_NAME_KEYS
        and key not in _NODE_TYPE_KEYS
    }
    properties.update({key: value for key, value in raw.items() if key not in used})
    return {
        "id": str(node_id),
        "name": str(name),
        "type": str(node_type),
        "properties": properties,
    }


def _edge_endpoint_id(value: Any) -> Any:
    """Return an endpoint id from either an id value or a nested node object."""
    if isinstance(value, dict):
        nested = _normalize_node(value)
        return nested["id"] if nested else None
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _normalize_edge(raw: Any) -> Dict[str, Any] | None:
    """Map an AIDP edge record to ``{id, source, target, relation, properties}``."""
    if not isinstance(raw, dict):
        return None
    source = _edge_endpoint_id(_first_non_blank(raw, _EDGE_SOURCE_KEYS))
    target = _edge_endpoint_id(_first_non_blank(raw, _EDGE_TARGET_KEYS))
    if source is None or target is None:
        return None
    relation = _first_non_blank(raw, _EDGE_RELATION_KEYS) or "related_to"
    edge_id = _first_non_blank(raw, _EDGE_ID_KEYS)
    used = set(
        _EDGE_ID_KEYS
        + _EDGE_RELATION_KEYS
        + _EDGE_SOURCE_KEYS
        + _EDGE_TARGET_KEYS
    ) | {"attrs"}
    attrs = raw.get("attrs") if isinstance(raw.get("attrs"), dict) else {}
    properties = dict(attrs)
    properties.update({key: value for key, value in raw.items() if key not in used})
    return {
        "id": str(edge_id) if edge_id is not None else f"{source}|{relation}|{target}",
        "source": str(source),
        "target": str(target),
        "relation": str(relation),
        "properties": properties,
    }


def _merge_node(nodes: Dict[str, Dict[str, Any]], node: Dict[str, Any]) -> None:
    current = nodes.get(node["id"])
    if current is None:
        nodes[node["id"]] = node
        return
    # A later occurrence usually carries the full attribute set; keep the first
    # label/type but fill in properties learned from the richer record.
    for key, value in node["properties"].items():
        current["properties"].setdefault(key, value)


def _normalize_graph_payload(payload: Any) -> Dict[str, Any]:
    """Normalize a sub-graph / edge-query payload to ``{nodes, edges}``.

    Accepts the documented ``[{head, edge, tail}]`` rows, flat edge records,
    ``{nodes, edges}`` payloads and the wrappers seen in mock/upstream samples.
    Nodes referenced by an edge are always emitted so a consumer never has to
    resolve a dangling id.
    """
    nodes: Dict[str, Dict[str, Any]] = {}
    edges: Dict[str, Dict[str, Any]] = {}

    if isinstance(payload, dict) and isinstance(payload.get("nodes"), list):
        for raw in payload["nodes"]:
            node = _normalize_node(raw)
            if node is not None:
                _merge_node(nodes, node)
        rows = payload.get("edges") if isinstance(payload.get("edges"), list) else []
    else:
        rows = _iterate_records(payload)

    for row in rows:
        if not isinstance(row, dict):
            continue
        edge_raw: Any = row
        head_raw = row.get("head") if isinstance(row.get("head"), dict) else None
        tail_raw = row.get("tail") if isinstance(row.get("tail"), dict) else None
        if isinstance(row.get("edge"), dict):
            edge_raw = row["edge"]
        edge = _normalize_edge(edge_raw)
        head = _normalize_node(head_raw) if head_raw is not None else None
        tail = _normalize_node(tail_raw) if tail_raw is not None else None
        if edge is None and head is not None and tail is not None:
            # Some deployments return the relation beside head/tail instead of
            # inside an edge object; rebuild the edge from the node ids so the
            # row is not silently dropped.
            relation = _first_non_blank(edge_raw, _EDGE_RELATION_KEYS) or "related_to"
            edge_id = (
                _first_non_blank(edge_raw, _EDGE_ID_KEYS)
                if isinstance(edge_raw, dict)
                else None
            )
            used = set(
                _EDGE_ID_KEYS
                + _EDGE_RELATION_KEYS
                + _EDGE_SOURCE_KEYS
                + _EDGE_TARGET_KEYS
            ) | {"attrs"}
            attrs = (
                edge_raw.get("attrs")
                if isinstance(edge_raw, dict)
                and isinstance(edge_raw.get("attrs"), dict)
                else {}
            )
            properties = dict(attrs)
            if isinstance(edge_raw, dict):
                properties.update(
                    {
                        key: value
                        for key, value in edge_raw.items()
                        if key not in used
                    }
                )
            edge = {
                "id": (
                    str(edge_id)
                    if edge_id is not None
                    else f"{head['id']}|{relation}|{tail['id']}"
                ),
                "source": head["id"],
                "target": tail["id"],
                "relation": str(relation),
                "properties": properties,
            }
        if edge is None:
            continue
        if head is not None:
            edge["source"] = head["id"]
            _merge_node(nodes, head)
        if tail is not None:
            edge["target"] = tail["id"]
            _merge_node(nodes, tail)
        if edge["source"] not in nodes:
            stub = _normalize_node({"id": edge["source"]})
            if stub is not None:
                _merge_node(nodes, stub)
        if edge["target"] not in nodes:
            stub = _normalize_node({"id": edge["target"]})
            if stub is not None:
                _merge_node(nodes, stub)
        edges.setdefault(edge["id"], edge)

    result: Dict[str, Any] = {
        "nodes": list(nodes.values()),
        "edges": list(edges.values()),
    }
    total_edge_count = None
    if isinstance(payload, dict):
        total_edge_count = payload.get("total_edge_count")
    if total_edge_count is None and rows and isinstance(rows[0], dict):
        total_edge_count = rows[0].get("total_count")
    if total_edge_count is not None:
        result["total_edge_count"] = _as_int(total_edge_count)
    return result


def _normalize_node_list(payload: Any) -> Dict[str, Any]:
    nodes: Dict[str, Dict[str, Any]] = {}
    for raw in _iterate_records(payload, preferred_key="nodes"):
        node = _normalize_node(raw)
        if node is not None:
            _merge_node(nodes, node)
    result: Dict[str, Any] = {"nodes": list(nodes.values())}
    if isinstance(payload, dict) and payload.get("total_count") is not None:
        result["total_count"] = _as_int(payload.get("total_count"))
    return result


def _normalize_statistics(payload: Any) -> Dict[str, Any]:
    raw = payload if isinstance(payload, dict) else {}
    node_stats = raw.get("node_statistics") or raw.get("node_type_statistics") or {}
    edge_stats = raw.get("edge_statistics") or raw.get("relation_statistics") or {}
    return {
        "total_node_count": _as_int(raw.get("total_node_count")),
        "total_edge_count": _as_int(raw.get("total_edge_count")),
        "node_statistics": _as_int_dict(node_stats),
        "edge_statistics": _as_int_dict(edge_stats),
    }


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _as_int_dict(value: Any) -> Dict[str, int]:
    if not isinstance(value, dict):
        return {}
    return {str(key): _as_int(count) for key, count in value.items()}


def _require_text(raw: Dict[str, Any], key: str, label: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            f"Graph triple {label} is required",
        )
    return value.strip()


def _normalize_terminology_item(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph terminology triple must be an object",
        )
    source_raw = raw.get("source")
    target_raw = raw.get("target")
    if not isinstance(source_raw, dict) or not isinstance(target_raw, dict):
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph terminology triple requires source and target objects",
        )
    source_term = _require_text(source_raw, "term", "source.term")
    target_term = _require_text(target_raw, "term", "target.term")
    relation = _require_text(raw, "relation", "relation")
    if source_term == target_term:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph terminology triple cannot link a term to itself",
        )
    item: Dict[str, Any] = {
        "source": {"term": source_term},
        "relation": relation,
        "target": {"term": target_term},
    }
    source_code = source_raw.get("term_code")
    if isinstance(source_code, str) and source_code.strip():
        item["source"]["term_code"] = source_code.strip()
    target_code = target_raw.get("term_code")
    if isinstance(target_code, str) and target_code.strip():
        item["target"]["term_code"] = target_code.strip()
    group_id = raw.get("group_id")
    if isinstance(group_id, str) and group_id.strip():
        item["group_id"] = group_id.strip()
    return item


def _normalize_alias_item(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph alias triple must be an object",
        )
    source_raw = raw.get("source")
    target_raw = raw.get("target")
    if not isinstance(source_raw, dict) or not isinstance(target_raw, dict):
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph alias triple requires source and target objects",
        )
    standard = _require_text(source_raw, "term", "source.term")
    alias = _require_text(target_raw, "alias", "target.alias")
    if standard == alias:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph alias triple cannot map a term to itself",
        )
    item = {"source": {"term": standard}, "target": {"alias": alias}}
    if code := _optional_text(source_raw.get("term_code")):
        item["source"]["term_code"] = code
    if group_id := _optional_text(raw.get("group_id")):
        item["group_id"] = group_id
    return item


def _normalize_delete_item(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph triple to delete must be an object",
        )
    source_raw = raw.get("source")
    target_raw = raw.get("target")
    if not isinstance(source_raw, dict) or not isinstance(target_raw, dict):
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph triple deletion requires source and target objects",
        )
    return {
        "source": {"term": _require_text(source_raw, "term", "source.term")},
        "relation": _require_text(raw, "relation", "relation"),
        "target": {"term": _require_text(target_raw, "term", "target.term")},
    }


def _validate_batch_size(items: List[Any]) -> None:
    if not items:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "At least one triple is required",
        )
    if len(items) > MAX_TRIPLES_PER_BATCH:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            f"At most {MAX_TRIPLES_PER_BATCH} triples can be submitted at once",
        )


def _validate_subgraph_args(
    seed_node_ids: List[str],
    chunk_id: str | None,
    hop: int,
    edge_limit_begin: int,
    edge_limit_count: int,
) -> None:
    if len(seed_node_ids) > MAX_SUBGRAPH_NODE_IDS:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            f"At most {MAX_SUBGRAPH_NODE_IDS} seed node ids can be expanded at once",
        )
    if chunk_id is not None and not chunk_id.strip():
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph chunk id cannot be blank",
        )
    if hop < 1 or hop > 3:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph expansion hop must be 1, 2 or 3",
        )
    _validate_page_window(edge_limit_begin, edge_limit_count)


def _validate_page_window(limit_begin: int, limit_count: int) -> None:
    if limit_begin < 0 or limit_begin > MAX_PAGE_OFFSET:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            f"Graph pagination offset must be between 0 and {MAX_PAGE_OFFSET}",
        )
    if limit_count < 1 or limit_count > MAX_PAGE_LIMIT:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            f"Graph page size must be between 1 and {MAX_PAGE_LIMIT}",
        )


# ==================== Public operations ====================


def get_graph_subgraph_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    seed_node_ids: List[str],
    hop: int = 1,
    edge_limit_begin: int = 0,
    edge_limit_count: int = 100,
    chunk_id: str | None = None,
) -> Dict[str, Any]:
    """Expand a seed set; empty seeds and no chunk ask AIDP for a preview."""
    normalized_ids = [
        str(node_id) for node_id in seed_node_ids if str(node_id).strip()
    ]
    normalized_chunk = (
        str(chunk_id).strip() if isinstance(chunk_id, str) else None
    )
    _validate_subgraph_args(
        normalized_ids, normalized_chunk, hop, edge_limit_begin, edge_limit_count
    )
    payload: Dict[str, Any] = {
        "kds_id": _graph_kds_id(kds_id),
        "seed_node_ids": normalized_ids,
        "hop": hop,
        "edge_limit_begin": edge_limit_begin,
        "edge_limit_count": edge_limit_count,
    }
    if normalized_chunk:
        payload["chunk_id"] = normalized_chunk
    data = _graph_request(server_url, api_key, "subgraph", kds_id, payload)
    return _normalize_graph_payload(data)


def get_graph_nodes_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    node_ids: List[str] | None = None,
    name: str | None = None,
    node_type: str | None = None,
    limit_begin: int = 0,
    limit_count: int = 20,
) -> Dict[str, Any]:
    """Read nodes by id or fuzzy name; at least one selector is required."""
    normalized_ids = [
        str(node_id).strip()
        for node_id in (node_ids or [])
        if str(node_id).strip()
    ]
    normalized_name = name.strip() if isinstance(name, str) else ""
    if not normalized_ids and not normalized_name:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph node query requires node_ids or name",
        )
    if len(normalized_ids) > 100:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "At most 100 graph node ids can be queried at once",
        )
    if normalized_name and len(normalized_name) > 256:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph node name must be at most 256 characters",
        )
    if node_type not in (None, "entity", "original_text", "event"):
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph node type must be entity, original_text or event",
        )
    _validate_page_window(limit_begin, limit_count)
    payload: Dict[str, Any] = {
        "kds_id": _graph_kds_id(kds_id),
        "limit_begin": limit_begin,
        "limit_count": limit_count,
    }
    if normalized_ids:
        payload["node_ids"] = normalized_ids
    if normalized_name:
        payload["name"] = normalized_name
    if node_type:
        payload["node_type"] = node_type
    data = _graph_request(server_url, api_key, "nodes_query", kds_id, payload)
    return _normalize_node_list(data)


def get_graph_statistics_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    node_statistics_topk: int = 3,
    edge_statistics_topk: int = 20,
) -> Dict[str, Any]:
    """Read whole-graph counts; type/relation details are top-k only."""
    if node_statistics_topk < 1 or node_statistics_topk > 10:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph node statistics topk must be between 1 and 10",
        )
    if edge_statistics_topk < 1 or edge_statistics_topk > 100:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph edge statistics topk must be between 1 and 100",
        )
    data = _graph_request(
        server_url,
        api_key,
        "statistics",
        kds_id,
        {
            "kds_id": _graph_kds_id(kds_id),
            "node_statistics_topk": node_statistics_topk,
            "edge_statistics_topk": edge_statistics_topk,
        },
    )
    return _normalize_statistics(data)


def search_graph_nodes_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    node_name: str,
    topk: int = 10,
) -> Dict[str, Any]:
    """Name-based entity search (upstream is vector similarity, not SQL LIKE)."""
    name = node_name.strip() if isinstance(node_name, str) else ""
    if not name:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph node search name is required",
        )
    if len(name) > 512:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph node search name must be at most 512 characters",
        )
    if topk < 1 or topk > 100:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph node search topk must be between 1 and 100",
        )
    data = _graph_request(
        server_url,
        api_key,
        "nodes_search_by_name",
        kds_id,
        {"kds_id": _graph_kds_id(kds_id), "node_name": name, "topk": topk},
    )
    return _normalize_node_list(data)


def query_graph_edges_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    edge_limit_count: int = 50,
    head_node_id: str | None = None,
    tail_node_id: str | None = None,
    edge_limit_begin: int = 0,
    relation_filter: List[str] | None = None,
    contains_count: bool = False,
) -> Dict[str, Any]:
    """Read a paged edge slice; total_count is returned only when requested."""
    _validate_page_window(edge_limit_begin, edge_limit_count)
    normalized_relations = [
        str(relation).strip()
        for relation in (relation_filter or [])
        if str(relation).strip()
    ]
    if len(normalized_relations) > 50:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "At most 50 relation filters can be supplied",
        )
    payload: Dict[str, Any] = {
        "kds_id": _graph_kds_id(kds_id),
        "edge_limit_begin": edge_limit_begin,
        "edge_limit_count": edge_limit_count,
        "contains_count": contains_count,
    }
    if head_node_id:
        payload["head_node_id"] = str(head_node_id)
    if tail_node_id:
        payload["tail_node_id"] = str(tail_node_id)
    if normalized_relations:
        payload["relation_filter"] = normalized_relations
    data = _graph_request(server_url, api_key, "edges_query", kds_id, payload)
    return _normalize_graph_payload(data)


def _mutation_count(raw: Dict[str, Any], key: str) -> Dict[str, int]:
    """Only report an explicit count. The triples contract does not require one."""
    value = raw.get(key)
    if isinstance(value, (int, str)) and str(value).isdecimal():
        return {key: int(value)}
    return {}


def add_graph_triples_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    triple_type: str,
    items: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Add terminology or alias triples in one atomic batch."""
    if triple_type not in ("terminology", "alias"):
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph triple type must be terminology or alias",
        )
    _validate_batch_size(items)
    if triple_type == "terminology":
        normalized = [_normalize_terminology_item(item) for item in items]
    else:
        normalized = [_normalize_alias_item(item) for item in items]
    data = _graph_request(
        server_url,
        api_key,
        "triples_add",
        kds_id,
        {
            "type": triple_type,
            "items": normalized,
        },
    )
    raw = data if isinstance(data, dict) else {}
    return {
        "status": raw.get("status"),
        "message": raw.get("message"),
        **_mutation_count(raw, "added_count"),
    }


def delete_graph_triples_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    items: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Delete terminology triples matched by source term + relation + target term."""
    _validate_batch_size(items)
    normalized = [_normalize_delete_item(item) for item in items]
    data = _graph_request(
        server_url,
        api_key,
        "triples_delete",
        kds_id,
        {"type": "terminology", "items": normalized},
    )
    raw = data if isinstance(data, dict) else {}
    return {
        "status": raw.get("status"),
        "message": raw.get("message"),
        **_mutation_count(raw, "deleted_count"),
    }


def update_graph_alias_mapping_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    action: str,
    entity: str,
    standard: str,
    new_standard: str | None = None,
) -> Dict[str, Any]:
    """Confirm, reject or re-point one alias mapping."""
    if action not in ("confirm", "reject", "edit"):
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Graph alias action must be confirm, reject or edit",
        )
    item: Dict[str, Any] = {
        "entity": _require_text({"entity": entity}, "entity", "entity"),
        "standard": _require_text({"standard": standard}, "standard", "standard"),
    }
    if action == "edit":
        item["new_standard"] = _require_text(
            {"new_standard": new_standard or ""}, "new_standard", "new_standard",
        )
    data = _graph_request(
        server_url,
        api_key,
        "alias_mapping_update",
        kds_id,
        {"action": action, **item},
    )
    raw = data if isinstance(data, dict) else {}
    return {
        "status": raw.get("status"),
        "message": raw.get("message"),
        "action": raw.get("action") or action,
    }


def _optional_text(value: Any) -> str | None:
    if value is None or value is False:
        return None
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, (int, float)):
        return str(value)
    return None


def _term_reference(raw: Any) -> Dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    return {
        "term": _optional_text(source.get("term")) or "",
        "term_code": _optional_text(source.get("term_code")),
    }


def _normalize_terminology_record(raw: Any) -> Dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    is_terminology = raw.get("is_terminoligy")
    if is_terminology is None:
        is_terminology = raw.get("is_terminology")
    if isinstance(is_terminology, str):
        is_terminology = is_terminology.strip().lower() in ("true", "1", "yes")
    elif not isinstance(is_terminology, bool):
        is_terminology = None
    return {
        "source": _term_reference(raw.get("source")),
        "relation": _optional_text(raw.get("relation")),
        "target": _term_reference(raw.get("target")),
        "group_id": _optional_text(raw.get("group_id")),
        # Keep the upstream spelling used by the 2026-11-18 sample.
        "is_terminoligy": is_terminology,
        "status": _optional_text(raw.get("status")),
    }


def _normalize_ordinary_record(raw: Any) -> Dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    chunk_ids = raw.get("chunk_ids")
    normalized_chunks: List[str] = []
    if isinstance(chunk_ids, list):
        normalized_chunks = [
            str(chunk_id).strip()
            for chunk_id in chunk_ids
            if chunk_id is not None and str(chunk_id).strip()
        ]
    return {
        "source": _optional_text(raw.get("source")),
        "relation": _optional_text(raw.get("relation")),
        "target": _optional_text(raw.get("target")),
        "chunk_ids": normalized_chunks,
        "status": _optional_text(raw.get("status")),
    }


def _normalize_mapping_record(raw: Any) -> Dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    score = raw.get("score")
    try:
        score = float(score) if score is not None and score != "" else None
    except (TypeError, ValueError):
        score = None
    confirmed = raw.get("is_confirmed", raw.get("confirmed"))
    if isinstance(confirmed, str):
        confirmed = confirmed.strip().lower() in ("true", "1", "yes")
    elif not isinstance(confirmed, bool):
        confirmed = None
    confirm_source = _optional_text(raw.get("confirm_source"))
    legacy_source = _optional_text(raw.get("confrim_source"))
    return {
        "entity": _optional_text(raw.get("entity")),
        "relation": _optional_text(raw.get("relation")),
        "standard": _optional_text(raw.get("standard") or raw.get("term")),
        "score": score,
        "is_confirmed": confirmed,
        # New spelling wins; the old misspelling is preserved for compatibility.
        "confirm_source": confirm_source or legacy_source,
        "confrim_source": legacy_source,
        "status": _optional_text(raw.get("status")),
    }


def query_graph_alias_mappings_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    entity: str | None = None,
    term: str | None = None,
    confirmed: bool | None = None,
    limit_offset: int = 0,
    limit_count: int = 20,
) -> Dict[str, Any]:
    """Query aliases by entity or standard term. Both paging fields allow zero."""
    filters = {key: value.strip() for key, value in (("entity", entity), ("term", term)) if value and value.strip()}
    if not filters or limit_offset < 0 or limit_count < 0:
        raise AppException(
            ErrorCode.COMMON_PARAMETER_INVALID,
            "Alias query requires an entity or term and non-negative pagination",
        )
    payload: Dict[str, Any] = {**filters, "limit_offset": limit_offset, "limit_count": limit_count}
    if confirmed is not None:
        payload["confirmed"] = confirmed
    data = _graph_request(server_url, api_key, "alias_mappings_query", kds_id, payload)
    rows = data.get("mappings", data.get("items")) if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise AppException(ErrorCode.AIDP_RESPONSE_ERROR, "Invalid alias mappings response")
    result = {"mappings": [row for item in rows if (row := _normalize_mapping_record(item)) is not None]}
    if isinstance(data, dict) and data.get("total_count") is not None:
        result["total_count"] = _as_int(data["total_count"])
    return result


def _extract_triple_groups(payload: Any) -> Dict[str, List[Any]]:
    groups: Dict[str, List[Any]] = {
        "terminology": [],
        "ordinary": [],
        "mappings": [],
    }
    if isinstance(payload, dict):
        for key in ("terminology", "ordinary", "mappings"):
            value = payload.get(key)
            if isinstance(value, list):
                groups[key].extend(value)
        return groups
    if isinstance(payload, list):
        for raw in payload:
            if not isinstance(raw, dict):
                continue
            record_type = _optional_text(raw.get("record_type")) or _optional_text(
                raw.get("type")
            )
            if record_type == "terminology":
                groups["terminology"].append(raw)
            elif record_type in ("ordinary", "normal"):
                groups["ordinary"].append(raw)
            elif record_type in ("mapping", "mappings", "alias"):
                groups["mappings"].append(raw)
            # No explicit record type: do not guess from field names.
    return groups


def query_graph_triples_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    page: int = 1,
    page_size: int = 20,
) -> Dict[str, Any]:
    """Read the three triple record groups through the temporary adapter."""
    data = _graph_request(
        server_url,
        api_key,
        "triples_query",
        kds_id,
        {
            "kds_id": _graph_kds_id(kds_id),
            "page": page,
            "page_size": page_size,
        },
    )
    groups = _extract_triple_groups(data)
    terminology = [
        record
        for record in (
            _normalize_terminology_record(raw) for raw in groups["terminology"]
        )
        if record is not None
    ]
    ordinary = [
        record
        for record in (
            _normalize_ordinary_record(raw) for raw in groups["ordinary"]
        )
        if record is not None
    ]
    mappings = [
        record
        for record in (
            _normalize_mapping_record(raw) for raw in groups["mappings"]
        )
        if record is not None
    ]
    return {
        "terminology": terminology,
        "ordinary": ordinary,
        "mappings": mappings,
        "counts": {
            "terminology": len(terminology),
            "ordinary": len(ordinary),
            "mappings": len(mappings),
        },
        # The real query, paging and ordering contract is not confirmed.
        "pagination_supported": False,
        "source": "temporary",
    }
