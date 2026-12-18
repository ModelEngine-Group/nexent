// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  AidpGraphNode,
  AidpGraphEdge,
} from "@/ext_components/aidp/shared/types/graph";
import type { GraphLayout } from "./graphLayout";
import { GraphGrid } from "./graphGrid";
import { nodeDegrees } from "./graphLevels";

export type GraphView =
  | { kind: "all" }
  | { kind: "groups" }
  | { kind: "near"; id: string }
  | { kind: "members"; ids: Set<string> };

export function projectGraph(
  nodes: AidpGraphNode[],
  edges: AidpGraphEdge[],
  layout: GraphLayout,
  mode: GraphView,
  relationCount: (count: number) => string
) {
  const groups = new Map<string, string[]>();
  const original = { nodes, edges, layout, groups };
  if (mode.kind === "all") return original;
  if (mode.kind !== "groups") {
    const ids = mode.kind === "members" ? mode.ids : new Set([mode.id]);
    if (mode.kind === "near") {
      for (const edge of edges) {
        if (edge.source === mode.id) ids.add(edge.target);
        if (edge.target === mode.id) ids.add(edge.source);
      }
    }
    const visible = nodes.filter((n) => ids.has(n.id));
    if (!visible.length) return original;
    return {
      ...original,
      layout: { ...layout, primaryIds: undefined },
      nodes: visible,
      edges: edges.filter((e) => ids.has(e.source) && ids.has(e.target)),
    };
  }

  // Use one real representative per community. Never send a group id to AIDP.
  const members = new Map<number, AidpGraphNode[]>();
  for (const node of nodes) {
    const key = layout.communities[node.id];
    const list = members.get(key);
    if (list) list.push(node);
    else members.set(key, [node]);
  }
  const degree = nodeDegrees(edges);
  const owner = new Map<string, string>();
  const positions: GraphLayout["positions"] = {};
  const radius: GraphLayout["radius"] = {};
  const occupied = new GraphGrid();
  const representatives: AidpGraphNode[] = [];
  for (const list of members.values()) {
    const root = list.reduce((a, b) =>
      (degree[a.id] || 0) >= (degree[b.id] || 0) ? a : b
    );
    const id = root.id;
    groups.set(
      id,
      list.map((node) => node.id)
    );
    let x = 0,
      y = 0;
    for (const item of list) {
      owner.set(item.id, id);
      x += layout.positions[item.id].x;
      y += layout.positions[item.id].y;
    }
    const size = 16 + Math.min(18, Math.log2(list.length) * 3);
    radius[id] = size;
    const cx = x / list.length,
      cy = y / list.length;
    // Two communities can have coincident centres.
    for (let i = 0; ; i++) {
      x = cx + Math.cos(i * 2.4) * Math.sqrt(i) * 28;
      y = cy + Math.sin(i * 2.4) * Math.sqrt(i) * 28;
      if (!occupied.overlaps(x, y, size + 6, size + 6)) break;
    }
    occupied.add(x, y, size + 6, size + 6);
    positions[id] = { x, y };
    representatives.push(root);
  }
  const links = new Map<
    string,
    { source: string; target: string; count: number }
  >();
  for (const edge of edges) {
    const source = owner.get(edge.source),
      target = owner.get(edge.target);
    if (!source || !target || source === target) continue;
    const key = JSON.stringify([source, target]);
    const link = links.get(key);
    if (link) link.count++;
    else links.set(key, { source, target, count: 1 });
  }
  return {
    nodes: representatives,
    edges: Array.from(links, ([id, { source, target, count }]) => ({
      id,
      source,
      target,
      relation: relationCount(count),
      properties: {},
    })),
    groups,
    layout: { ...layout, positions, radius, primaryIds: undefined },
  };
}
