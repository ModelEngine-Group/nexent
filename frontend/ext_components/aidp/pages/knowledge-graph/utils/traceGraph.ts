// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  AidpGraphNode,
  AidpGraphEdge,
} from "@/ext_components/aidp/shared/types/graph";

export interface RetrievalTrace {
  nodes: AidpGraphNode[];
  edges: AidpGraphEdge[];
  query: string;
  citationKeys: string[];
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);

function parseTrace(content: string): RetrievalTrace | null {
  let data: unknown;
  try {
    data = JSON.parse(content);
  } catch {
    return null;
  }
  if (!isObject(data) || !isObject(data.trace_graph)) return null;
  const graph = data.trace_graph;
  if (
    !isObject(graph.nodes) ||
    !Array.isArray(graph.edges) ||
    !Array.isArray(graph.edge_fields) ||
    graph.edge_fields.join(",") !== "source,relation,target,weight"
  )
    return null;
  const nodes: AidpGraphNode[] = [];
  const ids = new Set<string>();
  for (const [id, node] of Object.entries(graph.nodes)) {
    if (!/^[ECVN][1-9]\d*$/.test(id) || !isObject(node)) continue;
    nodes.push({
      id,
      type: typeof node.label === "string" ? node.label : "unknown",
      name: typeof node.text === "string" && node.text.trim() ? node.text : id,
      properties: typeof node.score === "number" ? { score: node.score } : {},
    });
    ids.add(id);
  }
  if (!nodes.length) return null;
  const edges: AidpGraphEdge[] = [];
  for (const row of graph.edges) {
    if (!Array.isArray(row)) continue;
    const [source, relation, target, weight] = row;
    if (
      !ids.has(source) ||
      !ids.has(target) ||
      typeof relation !== "string" ||
      !relation.trim()
    )
      continue;
    edges.push({
      id: String(edges.length),
      source,
      target,
      relation,
      properties: typeof weight === "number" ? { weight } : {},
    });
  }
  const keys = Array.isArray(data.citation_keys)
    ? data.citation_keys
    : Array.isArray(data.results)
      ? data.results.map((r) => (isObject(r) ? r.index : null))
      : [];
  return {
    nodes,
    edges,
    query: typeof data.query === "string" ? data.query : "",
    citationKeys: keys
      .filter((key) => typeof key === "string" || typeof key === "number")
      .map((key) => String(key).toLowerCase()),
  };
}

/** IDs are local to one call. Never merge graphs that happen to share E1 or C1. */
export function collectTrace(
  traces: Map<string, RetrievalTrace>,
  part: {
    content: string;
    tool_call_id?: string | null;
    unit_index?: number | null;
  }
) {
  const key = part.tool_call_id || "unit-" + (part.unit_index ?? traces.size);
  if (traces.has(key)) return;
  const trace = parseTrace(part.content);
  if (trace) traces.set(key, trace);
}

export function readTraceHistory(
  traces: Map<string, RetrievalTrace>,
  parts: readonly {
    type: string;
    toolName?: string;
    tool_call_id?: string;
    result?: unknown;
  }[]
) {
  // Older messages may only contain the complete tool response in execution logs.
  if (traces.size) return;
  for (const part of parts) {
    if (
      part.type === "tool-call" &&
      (part.toolName === "aidp_search" ||
        part.toolName === "ind_aidp_search") &&
      typeof part.result === "string" &&
      part.result.includes('"trace_graph"')
    ) {
      collectTrace(traces, {
        content: part.result,
        tool_call_id: part.tool_call_id,
      });
    }
  }
}
