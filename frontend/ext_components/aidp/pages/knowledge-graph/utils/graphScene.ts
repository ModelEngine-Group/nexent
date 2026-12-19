// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  AidpGraphEdge,
  AidpGraphNode,
} from "@/ext_components/aidp/shared/types/graph";
import type { GraphLayout, GraphPoint } from "./graphLayout";
import { GraphGrid } from "./graphGrid";
import type { EdgeRoute } from "./graphRouting";
export type { EdgeRoute } from "./graphRouting";

/** Degree of each node in the current edge set. */
const nodeDegrees = (edges: AidpGraphEdge[]): Record<string, number> => {
  const degree: Record<string, number> = {};
  for (const edge of edges) {
    degree[edge.source] = (degree[edge.source] || 0) + 1;
    degree[edge.target] = (degree[edge.target] || 0) + 1;
  }
  return degree;
};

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
  focus: Set<string>,
  relationLabel: (raw: string) => string,
  bounds?: { left: number; right: number; top: number; bottom: number }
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
  const gap = nodes.length <= 24 && scale < 0.7 ? 2 : 4;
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
      if (
        bounds &&
        (x - hw < bounds.left ||
          x + hw > bounds.right ||
          y - hh < bounds.top ||
          y + hh > bounds.bottom)
      )
        continue;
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
  const hub = nodes.reduce((best, node) =>
    (degree[node.id] ?? 0) > (degree[best.id] ?? 0) ? node : best
  );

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
      : focus.has(id) || (!selection && id === hub.id)
        ? 3
        : (degree[id] || 0) >= 4
          ? 2
          : 1;
    if (
      nodes.length > 24 &&
      ((priority < 2 && scale < 0.72) || (priority < 3 && scale < 0.44))
    )
      continue;
    candidates.push({ id, name, x, y, r, priority });
  }
  const drawEdge = (route: EdgeRoute, important: boolean) => {
    const { edge, segments } = route;
    let start = route.start;
    // Anchor labels to the same pieces used by the SVG and Canvas paths.
    const spans = segments.map(({ control, end }) => {
      const span = {
        start,
        control,
        end,
        length: Math.hypot(end.x - start.x, end.y - start.y),
      };
      start = end;
      return span;
    });
    const total = spans.reduce((sum, span) => sum + span.length, 0);
    const length = total * scale;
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
        for (const fraction of [0.5, 0.35, 0.65]) {
          let distance = total * fraction;
          const { start, control, end, length } =
            spans.find((span) => {
              if (distance <= span.length) return true;
              distance -= span.length;
              return false;
            }) ?? spans[0];
          const t = length ? distance / length : 0.5;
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
          x: x + dx * (r + hw + 0.5),
          y: y + dy * (r + hh + 0.5),
        }))
      );
    if (place(12, priority >= 3 ? 152 : 112)) continue;
    if (priority < 3 || place(5, 68)) continue;
    if (priority < 4 && id !== hub.id) continue;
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
    if (
      adjacent ||
      ((nodes.length <= 24 || scale >= 0.92) && (!selection || !focus.size))
    )
      drawEdge(route, false);
  }
  return labels;
}
