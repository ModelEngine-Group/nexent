# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""AIDP triple management. Project filtered edge pages into triple lists."""

from __future__ import annotations

from typing import Any, Literal
from urllib.parse import quote

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from ext_components.aidp.services.aidp_client import (
    _AIDP_READ_TIMEOUT_SECONDS,
    _request_aidp_json,
    _resolve_tenant_id,
)


MAX_TRIPLES_PER_BATCH = 1500
_TRIPLE_IMPORT_TIMEOUT_SECONDS = 300.0
MAX_PAGE_OFFSET = 100000
MAX_PAGE_LIMIT = 1000

TripleGroup = Literal["ordinary", "terminology", "mappings"]
_FILTERS = {
    "ordinary": {"is_terminology": False},
    "terminology": {"is_terminology": True, "relation": {"ne": "alias_of"}},
    "mappings": {"relation": "alias_of"},
}


def _graph_request(
    server_url: str, api_key: str, endpoint: str, kds_id: str, payload: dict,
    *, retry: bool = False, timeout: float = _AIDP_READ_TIMEOUT_SECONDS,
) -> dict:
    """Only read-only queries are safe to replay. Writes may already have committed on timeout."""
    tenant = quote(_resolve_tenant_id(), safe="")
    path = f"/KnowledgeBase/Tenants/{tenant}/KnowledgeBases/{quote(kds_id, safe='')}/{endpoint}"
    raw = _request_aidp_json(
        server_url, api_key, "POST", path, context=endpoint, json_body=payload, retry=retry, timeout=timeout,
    )
    error = raw.get("error") or {}
    code = error.get("code", raw.get("error_code"))
    if error or raw.get("success") is False or code:
        raise AppException(
            ErrorCode.AIDP_SERVICE_ERROR,
            error.get("message") or raw.get("error_msg") or raw.get("message") or f"AIDP {endpoint} failed",
            details={"upstream_code": code, "upstream_operation": endpoint},
        )
    data = raw.get("data", raw)
    if not isinstance(data, dict):
        raise AppException(ErrorCode.AIDP_RESPONSE_ERROR, f"Unexpected AIDP {endpoint} response")
    return data


def _optional_text(value: Any) -> str | None:
    if value is None or value is False:
        return None
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, (int, float)):
        return str(value)
    return None


def _name(node: dict) -> str:
    # Edges uses the node ID as a display fallback. It is not a writable term.
    return node["name"] if node["name"] != node["id"] else ""


def _term(node: dict) -> dict:
    return {"term": _name(node), "term_code": _optional_text(node["attrs"].get("term_code"))}


def _project_row(group: TripleGroup, row: dict) -> dict:
    head, edge, tail = row["head"], row["edge"], row["tail"]
    attrs = edge["attrs"]
    common = {"edge_id": edge["id"], "relation": edge["relation"]}
    if group == "terminology":
        return {
            **common, "source": _term(head), "target": _term(tail),
            "group_id": _optional_text(attrs.get("group_id")),
        }
    if group == "mappings":
        confirmed = attrs.get("is_confirmed")
        return {
            **common, "entity": _name(head), "standard": _name(tail),
            "standard_code": _optional_text(tail["attrs"].get("term_code")),
            "group_id": _optional_text(attrs.get("group_id")), "score": attrs.get("score"),
            "is_confirmed": confirmed if isinstance(confirmed, bool) else None,
            "confirm_source": _optional_text(attrs.get("confirm_source")),
        }
    chunks = list(attrs.get("chunk_ids") or [])
    for node in (head, tail):
        if node["node_type"] == "original_text":
            chunks.append(node["attrs"].get("chunk_id"))
    return {
        **common, "source": head["name"], "target": tail["name"],
        "source_type": head["node_type"], "target_type": tail["node_type"],
        "weight": attrs.get("weight"),
        "chunk_ids": list(dict.fromkeys(text for value in chunks if (text := _optional_text(value)))),
    }


def query_graph_triples_impl(
    server_url: str, api_key: str, kds_id: str, page: int = 1, page_size: int = 20,
    *, group: TripleGroup, contains_count: bool = True,
) -> dict:
    """One provider page, preserving the order and count of the selected group."""
    offset = (page - 1) * page_size
    if offset > MAX_PAGE_OFFSET:
        raise AppException(ErrorCode.COMMON_PARAMETER_INVALID, f"Edge offset cannot exceed {MAX_PAGE_OFFSET}")
    data = _graph_request(
        server_url, api_key, "KnowledgeGraph/Edges", kds_id,
        {
            "edge_limit_begin": offset, "edge_limit_count": page_size,
            "contains_count": contains_count, "relation_filter": _FILTERS[group],
        },
        retry=True,
    )
    edges = data.get("edges")
    if not isinstance(edges, list):
        raise AppException(ErrorCode.AIDP_RESPONSE_ERROR, "AIDP Edges response is missing edges")
    groups = {"ordinary": [], "terminology": [], "mappings": []}
    try:
        groups[group] = [_project_row(group, row) for row in edges]
    except (KeyError, TypeError) as exc:
        raise AppException(ErrorCode.AIDP_RESPONSE_ERROR, "Invalid AIDP Edges record") from exc
    total = data.get("total_count")
    if total is None:
        total = edges[0].get("total_count") if edges else (0 if not offset else None)
    return {
        **groups, "total_edge_count": total,
        "has_more": offset + page_size < total if total is not None else len(edges) == page_size,
    }


def query_graph_alias_mappings_impl(
    server_url: str, api_key: str, kds_id: str, keyword: str, page: int = 1, page_size: int = 20,
) -> dict:
    """Try the exact alias first, then the standard term only if no alias matches."""
    offset = (page - 1) * page_size

    def query(field: str) -> dict:
        return _graph_request(
            server_url, api_key, "Triples/AliasMappings/Query", kds_id,
            {field: keyword, "offset": offset, "limit": page_size},
            retry=True,
        )

    data = query("entity")
    if data["total"] == 0:
        data = query("term")

    rows = []
    for item in data["mappings"]:
        entity, standard, score = item["entity"], item["standard"], item["score"]
        rows.append({
            "edge_id": f"{entity}__alias_of__{standard}",
            "relation": "alias_of",
            "entity": entity,
            "standard": standard,
            "score": score if type(score) in (int, float) else None,
            "is_confirmed": item["is_confirmed"],
            "confirm_source": item["confirm_source"],
        })
    return {
        "terminology": [], "ordinary": [], "mappings": rows,
        "total_edge_count": data["total"], "has_more": offset + page_size < data["total"],
    }


def _mutation_count(raw: dict[str, Any], key: str, upstream_key: str | None = None) -> dict[str, int]:
    """Only report an explicit count. The triples contract does not require one."""
    value = raw.get(upstream_key or key, raw.get(key))
    if isinstance(value, (int, str)) and str(value).isdecimal():
        return {key: int(value)}
    return {}


def add_graph_triples_impl(
    server_url: str, api_key: str, kds_id: str, triple_type: str, items: list[dict],
    *, is_import: bool = False,
) -> dict:
    """Submit one validated batch; only Excel imports use the longer deadline."""
    try:
        raw = _graph_request(
            server_url, api_key, "Triples/Add", kds_id, {"type": triple_type, "items": items},
            timeout=_TRIPLE_IMPORT_TIMEOUT_SECONDS if is_import else _AIDP_READ_TIMEOUT_SECONDS,
        )
    except AppException as exc:
        if exc.details.get("reason") == "timeout":
            raise AppException(
                ErrorCode.AIDP_CONNECTION_ERROR, "AIDP triple submission timed out",
                details={"reason": "triple_submission_timeout"},
            ) from exc
        raise
    return {
        "status": raw.get("status"), "message": raw.get("message"),
        **_mutation_count(raw, "added_count", "add_count"),
    }


def delete_graph_triples_impl(server_url: str, api_key: str, kds_id: str, items: list[dict]) -> dict:
    raw = _graph_request(
        server_url, api_key, "Triples/Delete", kds_id, {"type": "terminology", "items": items},
    )
    return {
        "status": raw.get("status"), "message": raw.get("message"), **_mutation_count(raw, "deleted_count"),
    }


def update_graph_alias_mapping_impl(
    server_url: str, api_key: str, kds_id: str, action: str, items: list[dict],
) -> dict:
    raw = _graph_request(
        server_url, api_key, "Triples/AliasMappings", kds_id, {"action": action, "items": items},
    )
    return {"status": raw.get("status"), "message": raw.get("message"), "action": raw.get("action", action)}
