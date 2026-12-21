# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compact, model-facing representation of the FusionSearch retrieval graph."""

import json
import math
from collections import defaultdict
from typing import Any


_DESCRIPTION = (
    "This graph shows relationships retrieved for the current query. "
    "Read each edge in edge_fields order, from source to target. Look up both IDs in nodes. "
    "Use relation_definitions for built-in relations. "
    "Node scores and edge weights are retrieval signals only. They do not establish factual accuracy. "
    "Graph IDs are local to this response and are not citation markers. "
    "Cite a result using its reference_mark only when its text supports the claim."
)
_RELATIONS = {
    "text_conclude": "The source entity was extracted from the target chunk.",
    "node_2_event": "The source entity participates in the target event. Its name appears in the event text.",
    "event_2_chunk": "The source event was extracted from the target chunk.",
    "synonym": "The entities were matched as synonyms during entity disambiguation.",
    "CHUNK_HOP": "The two chunks share a standard term after alias normalization.",
    "alias_of": "The source is an alias of the target standard term.",
    "cite": "The target document explicitly cites the source document in its reference list.",
    "implicit_cite": "Text similarity suggests a possible citation without an explicit reference.",
    "has_version": "The nodes represent versions of the same document or provision.",
}
_PREFIXES = {"entity": "E", "chunk": "C", "event": "V"}
_LABELS = {"original_text": "chunk", "chunk": "chunk", "entity": "entity", "event": "event"}


def _text(value: Any) -> str:
    return value if isinstance(value, str) and value.strip() else ""


def _number(value: Any) -> int | float | None:
    if type(value) is int or (isinstance(value, float) and math.isfinite(value)):
        return value
    return None


def compact_trace_graph(graph: Any) -> dict | None:
    """Keep every directed edge, even parallel edges and edges with unnamed endpoints."""
    if not isinstance(graph, dict):
        return None

    ids: dict[str, str] = {}
    nodes: dict[str, dict] = {}
    counters: dict[str, int] = defaultdict(int)

    def node_id(raw_id: str, label: str = "") -> str:
        if raw_id not in ids:
            kind = label or raw_id.partition(":")[0]
            kind = _LABELS.get(kind, label or "unknown")
            prefix = _PREFIXES.get(kind, "N")
            counters[prefix] += 1
            short_id = f"{prefix}{counters[prefix]}"
            ids[raw_id] = short_id
            nodes[short_id] = {"label": kind}
        return ids[raw_id]

    raw_nodes = graph.get("nodes")
    for item in raw_nodes if isinstance(raw_nodes, list) else ():
        if not isinstance(item, dict) or not (raw_id := _text(item.get("graph_id"))):
            continue
        node = nodes[node_id(raw_id, _text(item.get("label")))]
        if name := _text(item.get("text")):
            node["text"] = name
        if (score := _number(item.get("score"))) is not None:
            node["score"] = score

    edges = []
    definitions = {}
    raw_edges = graph.get("edges")
    for item in raw_edges if isinstance(raw_edges, list) else ():
        if not isinstance(item, dict):
            continue
        source = _text(item.get("source"))
        target = _text(item.get("target"))
        relation = _text(item.get("relation"))
        if not (source and target and relation):
            continue
        edges.append([node_id(source), relation, node_id(target), _number(item.get("weight"))])
        if relation in _RELATIONS:
            definitions[relation] = _RELATIONS[relation]

    if not nodes:
        return None
    return {
        "description": _DESCRIPTION,
        "nodes": nodes,
        "edge_fields": ["source", "relation", "target", "weight"],
        "edges": edges,
        "relation_definitions": definitions,
    }


def emit_trace_graph(observer, graph: dict | None, results: list[dict], query: str) -> None:
    """Persist one graph per retrieval, independently of truncated execution logs."""
    if not observer or not graph:
        return
    from ...utils.observer import ProcessType

    observer.add_message(
        "",
        ProcessType.AIDP_TRACE_GRAPH,
        json.dumps({
            "trace_graph": graph,
            "query": query,
            "citation_keys": [result["index"] for result in results if result.get("index")],
        }, ensure_ascii=False),
    )
