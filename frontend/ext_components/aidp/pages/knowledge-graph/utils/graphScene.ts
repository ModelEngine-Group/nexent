// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  AidpGraphNode,
  AidpGraphEdge,
} from "@/ext_components/aidp/shared/types/graph";
import type { GraphLayout, GraphPoint } from "./graphLayout";
import { GraphGrid } from "./graphGrid";
import { nodeDegrees } from "./graphLevels";

export interface EdgeRoute {
  edge: AidpGraphEdge;
  path: string;
  start: GraphPoint;
  end: GraphPoint;
  control: GraphPoint;
}

// A common path for rendering, pointer hit testing and label placement.
export function routeEdges(edges: AidpGraphEdge[], layout: GraphLayout) {
  const pairs = new Map<string, AidpGraphEdge[]>();
  for (const edge of edges) {
    const key = JSON.stringify([edge.source, edge.target].sort());
    const group = pairs.get(key);
    if (group) group.push(edge);
    else pairs.set(key, [edge]);
  }
  const routes: EdgeRoute[] = [];
  for (const group of pairs.values()) {
    group.forEach((edge, index) => {
      const a = layout.positions[edge.source],
        b = layout.positions[edge.target];
      if (!a || !b) return;
      const dx = b.x - a.x,
        dy = b.y - a.y;
      const length = Math.hypot(dx, dy);
      const offset =
        (index - (group.length - 1) / 2) *
        50 *
        (edge.source > edge.target ? -1 : 1);
      const control = length
        ? {
            x: (a.x + b.x) / 2 - (offset * dy) / length,
            y: (a.y + b.y) / 2 + (offset * dx) / length,
          }
        : { x: a.x, y: a.y - 88 - index * 52 };
      const endpoint = (point: GraphPoint, r: number, side: number) => {
        const angle =
          Math.atan2(control.y - point.y, control.x - point.x) +
          (length ? 0 : side * 1.05);
        return {
          x: point.x + r * Math.cos(angle),
          y: point.y + r * Math.sin(angle),
        };
      };
      const start = endpoint(a, (layout.radius[edge.source] || 14) + 2, -1);
      const end = endpoint(b, (layout.radius[edge.target] || 14) + 4, 1);
      const path = `M${start.x} ${start.y} Q${control.x} ${control.y} ${end.x} ${end.y}`;
      routes.push({ edge, start, end, control, path });
    });
  }
  return routes;
}

export interface SceneLabel extends GraphPoint {
  text: string;
  kind: "node" | "edge";
  id: string;
  size: number;
  leader?: boolean;
}

const directions = [
  [0, 1],
  [0, -1],
  [1, 0],
  [-1, 0],
  [1, 1],
  [-1, 1],
  [1, -1],
  [-1, -1],
];
export const LABEL_FONT = "Arial, 'Microsoft YaHei', sans-serif";

export function placeLabels(
  nodes: AidpGraphNode[],
  routes: EdgeRoute[],
  layout: GraphLayout,
  scale: number,
  selection: { kind: "node" | "edge"; id: string } | null,
  main: Set<string>,
  matches: Set<string>,
  focus: Set<string>,
  grouped: boolean,
  relationLabel: (raw: string) => string
) {
  const labels: SceneLabel[] = [];
  if (!nodes.length || typeof document === "undefined") return labels;
  const ctx = document.createElement("canvas").getContext("2d");
  if (!ctx) return labels;
  const grid = new GraphGrid();
  const degree = nodeDegrees(routes.map((route) => route.edge));
  const segmenter =
    typeof Intl.Segmenter === "function"
      ? new Intl.Segmenter(undefined, { granularity: "grapheme" })
      : null;
  const fontScale = Math.min(1.35, Math.max(0.9, Math.sqrt(scale)));
  const normalSize = 12 * fontScale;
  const edgeSize = 11 * fontScale;
  const gap = 4;
  const measure = (full: string, limit: number, px: number, size: number) => {
    ctx.font = `${size}px ${LABEL_FONT}`;
    const chars: string[] = [];
    for (const part of segmenter ? segmenter.segment(full) : full) {
      if (chars.length > limit) break;
      chars.push(typeof part === "string" ? part : part.segment);
    }
    let count = Math.min(limit, chars.length);
    while (count > 0) {
      const text =
        chars.slice(0, count).join("") + (count < chars.length ? "…" : "");
      const width = ctx.measureText(text).width;
      if (width <= px) return { text, width };
      count--;
    }
    return null;
  };
  const reserve = (
    kind: SceneLabel["kind"],
    id: string,
    full: string,
    limit: number,
    width: number,
    size: number,
    positions: (hw: number, hh: number) => GraphPoint[],
    leader = false
  ) => {
    const fitted = measure(full, limit, width, size);
    if (!fitted) return;
    const hw = fitted.width / 2 + gap,
      hh = size * 0.65 + gap;
    for (const { x, y } of positions(hw, hh)) {
      if (grid.overlaps(x, y, hw, hh)) continue;
      grid.add(x, y, hw, hh);
      labels.push({
        kind,
        id,
        text: fitted.text,
        leader,
        x: x / scale,
        y: y / scale,
        size: size / scale,
      });
      return true;
    }
  };
  const candidates = [];
  for (const { id, name } of nodes) {
    const p = layout.positions[id];
    if (!p) continue;
    const x = p.x * scale,
      y = p.y * scale;
    const selected = selection?.kind === "node" && id === selection.id;
    const r = ((layout.radius[id] || 14) + (selected ? 7 : 0)) * scale + 2;
    grid.add(x, y, r, r);
    const priority = selected
      ? 6
      : matches.has(id)
        ? 5
        : main.has(id)
          ? 4
          : focus.has(id)
            ? 3
            : grouped || (degree[id] || 0) >= 4
              ? 2
              : 1;
    if ((priority < 2 && scale < 0.72) || (priority < 3 && scale < 0.44))
      continue;
    candidates.push({ id, name, x, y, r, priority });
  }
  const drawEdge = (route: EdgeRoute, important: boolean) => {
    const { edge, start, end, control } = route;
    const length = Math.hypot(end.x - start.x, end.y - start.y) * scale;
    const width = Math.min(
      important ? 164 : 120,
      edge.source === edge.target ? 100 : length - 10
    );
    if (width < 28 && !important) return;
    reserve(
      "edge",
      edge.id,
      relationLabel(edge.relation),
      16,
      important ? Math.max(76, width) : width,
      edgeSize,
      (_hw, hh) => {
        const options = [];
        for (const t of [0.5, 0.35, 0.65]) {
          const u = 1 - t;
          const x =
            (u * u * start.x + 2 * t * u * control.x + t * t * end.x) * scale;
          const y =
            (u * u * start.y + 2 * t * u * control.y + t * t * end.y) * scale;
          options.push({ x, y: y - hh }, { x, y: y + hh }, { x, y });
        }
        return options;
      }
    );
  };
  const chosen =
    selection?.kind === "edge"
      ? routes.find((r) => r.edge.id === selection.id)
      : undefined;
  if (chosen) drawEdge(chosen, true);
  candidates.sort(
    (a, b) =>
      b.priority - a.priority || (degree[b.id] || 0) - (degree[a.id] || 0)
  );
  for (const { id, name, x, y, r, priority } of candidates) {
    const place = (limit: number, width: number) =>
      reserve("node", id, name, limit, width, normalSize, (hw, hh) =>
        directions.map(([dx, dy]) => ({
          x: x + dx * (r + hw),
          y: y + dy * (r + hh),
        }))
      );
    if (place(12, priority >= 3 ? 152 : 112)) continue;
    if (priority < 3 || place(5, 68)) continue;
    if (priority < 4) continue;
    // A short callout can reach a free patch outside a crowded hub.
    reserve(
      "node",
      id,
      name,
      5,
      68,
      normalSize,
      () => {
        const points = [];
        for (let distance = r + 22; distance <= r + 110; distance += 10) {
          for (let i = 0; i < 20; i++) {
            const angle = (Math.PI * i) / 10;
            points.push({
              x: x + Math.cos(angle) * distance,
              y: y + Math.sin(angle) * distance,
            });
          }
        }
        return points;
      },
      true
    );
  }
  for (const route of routes) {
    if (route === chosen) continue;
    const { edge } = route;
    const adjacent =
      selection?.kind === "node" &&
      (edge.source === selection.id || edge.target === selection.id);
    if (adjacent || (scale >= 0.92 && (!selection || !focus.size)))
      drawEdge(route, false);
  }
  return labels;
}
