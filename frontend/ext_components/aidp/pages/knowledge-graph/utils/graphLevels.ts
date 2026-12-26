// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  AidpGraphEdge,
  AidpGraphNode,
} from "@/ext_components/aidp/shared/types/graph";

import { components } from "./graphPacking";

/** Default and maximum cumulative subgraph sizes, independent of AIDP paging. */
export const GRAPH_NODE_LIMIT = 10000;
export const GRAPH_MAX_NODES = 1000;
/** The fixed contract accepts at most 100 seed ids in one sub-graph request. */
export const GRAPH_MAX_EXPANSION_SEEDS = 100;

/**
 * Level of every node as the global shortest hop distance from any main node.
 *
 * Edges are treated as undirected for exploration, so a relation pointing in
 * either direction contributes one hop. Nodes unreachable from every main node
 * are absent from the result (the UI shows them as "outside").
 */
export const computeNodeLevels = (
  nodes: AidpGraphNode[],
  edges: AidpGraphEdge[],
  mainNodeIds: string[]
): Record<string, number> => {
  const nodeIds = new Set(nodes.map((node) => node.id));
  const adjacency = new Map<string, string[]>();
  for (const node of nodes) adjacency.set(node.id, []);
  for (const edge of edges) {
    if (!nodeIds.has(edge.source) || !nodeIds.has(edge.target)) continue;
    adjacency.get(edge.source)?.push(edge.target);
    adjacency.get(edge.target)?.push(edge.source);
  }

  const levels: Record<string, number> = {};
  const queue: string[] = [];
  for (const id of mainNodeIds) {
    if (!nodeIds.has(id) || levels[id] !== undefined) continue;
    levels[id] = 0;
    queue.push(id);
  }

  // A main node is always an anchor even if it has no visible edge yet.
  if (queue.length === 0 && mainNodeIds.length > 0) {
    for (const id of mainNodeIds) {
      if (nodeIds.has(id)) {
        levels[id] = 0;
        queue.push(id);
      }
    }
  }

  for (let head = 0; head < queue.length; head += 1) {
    const current = queue[head];
    const nextLevel = (levels[current] ?? 0) + 1;
    for (const neighbour of adjacency.get(current) || []) {
      if (levels[neighbour] !== undefined) continue;
      levels[neighbour] = nextLevel;
      queue.push(neighbour);
    }
  }

  return levels;
};

/** Highest assigned level in the current view. */
export const maxNodeLevel = (levels: Record<string, number>): number => {
  const values = Object.values(levels);
  return values.length === 0 ? 0 : Math.max(...values);
};

/**
 * Nodes whose "next layer" can be collapsed: they have at least one visible
 * neighbour exactly one hop deeper than themselves.
 */
export const collapsibleNodeIds = (
  nodes: AidpGraphNode[],
  edges: AidpGraphEdge[],
  levels: Record<string, number>
): string[] => {
  const nodeIds = new Set(nodes.map((node) => node.id));
  const collapsible = new Set<string>();
  for (const edge of edges) {
    if (!nodeIds.has(edge.source) || !nodeIds.has(edge.target)) continue;
    const sourceLevel = levels[edge.source];
    const targetLevel = levels[edge.target];
    if (sourceLevel === undefined || targetLevel === undefined) continue;
    // Main nodes can collapse their next layer too; the node itself is always
    // retained by the collapse operation, only its deeper edges are removed.
    if (targetLevel === sourceLevel + 1) collapsible.add(edge.source);
    if (sourceLevel === targetLevel + 1) collapsible.add(edge.target);
  }
  return Array.from(collapsible);
};

/** Degree of each node in the current edge set. */
export const nodeDegrees = (edges: AidpGraphEdge[]): Record<string, number> => {
  const degree: Record<string, number> = {};
  for (const edge of edges) {
    degree[edge.source] = (degree[edge.source] || 0) + 1;
    degree[edge.target] = (degree[edge.target] || 0) + 1;
  }
  return degree;
};

/** Keep the preview root in the same largest component as the camera. */
export const pickPreviewMainNode = (
  nodes: AidpGraphNode[],
  edges: AidpGraphEdge[]
): string | null => {
  if (nodes.length === 0) return null;
  const { parts } = components({ nodes, edges });
  const main = parts.reduce((a, b) =>
    a.nodes.length >= b.nodes.length ? a : b
  );
  const degree = nodeDegrees(edges);
  return main.nodes.sort((first, second) => {
    const difference = (degree[second.id] || 0) - (degree[first.id] || 0);
    return difference !== 0 ? difference : first.id.localeCompare(second.id);
  })[0].id;
};
