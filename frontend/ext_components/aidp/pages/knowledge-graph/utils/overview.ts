// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  AidpGraphEdge,
  AidpGraphNode,
} from "@/ext_components/aidp/shared/types/graph";
import type { GraphLayout } from "./graphLayout";

export type Points = {
  xy: Float32Array;
  degree: Uint32Array;
  kind: Uint8Array;
  labels: [number, string][];
};
export type Links = {
  ends: Uint32Array;
  types: Uint32Array;
  relations: string[];
  offsets: Uint32Array;
  incident: Uint32Array;
};
export type GraphMap = Points &
  Partial<Links> & { names?: string[]; ids?: string[]; edgeNames?: string[] };
export const kinds = ["entity", "event", "original_text"];

export function adjacency(ends: Uint32Array, count: number) {
  const offsets = new Uint32Array(count + 1);
  for (let i = 0; i < ends.length; i++)
    if (i % 2 === 0 || ends[i] !== ends[i - 1]) offsets[ends[i] + 1]++;
  for (let i = 1; i <= count; i++) offsets[i] += offsets[i - 1];
  const cursor = offsets.slice(),
    incident = new Uint32Array(ends.length);
  for (let i = 0; i < ends.length; i++)
    if (i % 2 === 0 || ends[i] !== ends[i - 1])
      incident[cursor[ends[i]]++] = i >>> 1;
  return { offsets, incident };
}

export function other(ends: Uint32Array, e: number, id: number) {
  return ends[e * 2] === id ? ends[e * 2 + 1] : ends[e * 2];
}

export function localMap(
  nodes: AidpGraphNode[],
  edges: AidpGraphEdge[],
  layout: GraphLayout,
  label: (name: string) => string
): GraphMap {
  const ids = nodes.map((n) => n.id),
    index = new Map(ids.map((id, i) => [id, i]));
  const xy = new Float32Array(ids.length * 2);
  const kind = Uint8Array.from(nodes, (n) =>
    n.type === "event"
      ? 1
      : n.type === "original_text" || n.type === "text"
        ? 2
        : 0
  );
  ids.forEach((id, i) => {
    const { x, y } = layout.positions[id];
    xy[i * 2] = x;
    xy[i * 2 + 1] = y;
  });
  const ends = new Uint32Array(edges.length * 2);
  edges.forEach((edge, i) => {
    ends[2 * i] = index.get(edge.source)!;
    ends[2 * i + 1] = index.get(edge.target)!;
  });
  const { offsets, incident } = adjacency(ends, ids.length);
  const degree = Uint32Array.from(ids, (_, i) => offsets[i + 1] - offsets[i]);
  const top = ids
    .map((_, i) => i)
    .sort((a, b) => degree[b] - degree[a])
    .slice(0, 60);
  return {
    xy,
    edgeNames: edges.map((e) => label(e.relation)),
    kind,
    ids,
    names: nodes.map((n) => n.name),
    degree,
    ends,
    offsets,
    incident,
    labels: top.map((i) => [i, nodes[i].name]),
  };
}
