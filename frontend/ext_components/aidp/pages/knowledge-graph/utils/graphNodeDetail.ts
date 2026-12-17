// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  AidpGraphEdge,
  AidpGraphNode,
} from "@/ext_components/aidp/shared/types/graph";

export interface NodeLink {
  edgeId: string;
  node: AidpGraphNode;
  relation: string;
  incoming: boolean;
}

// Index only the current projection. Aggregated community links have no
// business meaning and must not be offered as node navigation targets.
export function indexVisibleGraph(
  nodes: AidpGraphNode[],
  edges: AidpGraphEdge[]
) {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const chunks = new Map<string, AidpGraphNode[]>();
  for (const node of nodes) {
    if (!isChunk(node)) continue;
    const id = nodeSource(node).chunk;
    if (!id) continue;
    const items = chunks.get(id);
    if (items) items.push(node);
    else chunks.set(id, [node]);
  }
  const links = new Map<string, NodeLink[]>();
  const add = (id: string, link: NodeLink) => {
    const row = links.get(id);
    if (row) row.push(link);
    else links.set(id, [link]);
  };
  for (const { id: edgeId, source, target, relation } of edges) {
    const from = byId.get(source);
    const to = byId.get(target);
    if (!from || !to) continue;
    add(source, { edgeId, node: to, relation, incoming: false });
    if (source !== target)
      add(target, { edgeId, node: from, relation, incoming: true });
  }
  return {
    byId,
    links,
    chunks,
    edgesById: new Map(edges.map((edge) => [edge.id, edge])),
  };
}

export function nodeText(value: unknown): string {
  if (typeof value === "string") return value.trim();
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return "";
}

export function searchScore(node?: AidpGraphNode): string | undefined {
  const score = node?.properties.score ?? node?.properties.similarity;
  if (!nodeText(score) || !Number.isFinite(Number(score))) return undefined;
  return Number(score).toFixed(3);
}

export function nodeSource(node: AidpGraphNode) {
  const p = node.properties;
  const file =
    nodeText(p.doc_id) || nodeText(p.file_uuid) || nodeText(p.fileUuid);
  const chunk = nodeText(p.chunk_id) || nodeText(p.chunkId);
  const name =
    nodeText(p.original_file_name) ||
    nodeText(p.originalFileName) ||
    nodeText(p.file_name) ||
    nodeText(p.fileName);
  const chunkIds = Array.isArray(p.chunk_ids)
    ? Array.from(new Set(p.chunk_ids.map(nodeText).filter(Boolean)))
    : [];
  return { file, chunk, name, chunkIds };
}

export function isChunk(node: AidpGraphNode) {
  return node.type === "original_text" || node.type === "text";
}

// Only resolve loaded source nodes. An ambiguous chunk ID alone does not
// identify a document, and a graph node ID is never a file ID.
export function loadedSources(
  node: AidpGraphNode,
  graph: ReturnType<typeof indexVisibleGraph>
) {
  if (isChunk(node)) return [];
  const sources = new Map<string, AidpGraphNode>();
  for (const link of graph.links.get(node.id) ?? []) {
    if (
      !link.incoming &&
      isChunk(link.node) &&
      (link.relation === "text_conclude" || link.relation === "event_2_chunk")
    ) {
      sources.set(link.node.id, link.node);
    }
  }
  const { chunkIds, file } = nodeSource(node);
  for (const id of chunkIds) {
    const candidates = graph.chunks.get(id) ?? [];
    const matching = file
      ? candidates.filter((n) => nodeSource(n).file === file)
      : candidates;
    if (matching.length === 1) sources.set(matching[0].id, matching[0]);
  }
  return Array.from(sources.values());
}

// alias_of may be returned in both directions. An arrow alone does not
// identify a canonical term.
export function aliasRole(node: AidpGraphNode, other: AidpGraphNode) {
  const current = node.properties.is_standard === true;
  const peer = other.properties.is_standard === true;
  if (current === peer) return undefined;
  return current
    ? "aidpKnowledge.graphAliasStandard"
    : "aidpKnowledge.graphAliasValue";
}

export function chunkText(node: AidpGraphNode) {
  return (
    nodeText(node.properties.text) ||
    (node.name !== node.id && node.name !== nodeSource(node).name
      ? node.name
      : "")
  );
}
