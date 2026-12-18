// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { GraphGrid } from "./graphGrid";
import type { GraphLayout, GraphPoint, LayoutInput } from "./graphLayout";

export type Component = Pick<LayoutInput, "nodes" | "edges">;

// Connectivity is undirected for packing only. Keep the original directed
// edges, including parallel edges, for forces, rendering and navigation.
export function components({ nodes, edges }: Component) {
  const neighbors = new Map(nodes.map(({ id }) => [id, new Set<string>()]));
  for (const { source, target } of edges) {
    if (source === target || !neighbors.has(source) || !neighbors.has(target))
      continue;
    neighbors.get(source)!.add(target);
    neighbors.get(target)!.add(source);
  }
  const owner = new Map<string, Component>();
  const parts: Component[] = [];
  for (const { id } of nodes) {
    if (owner.has(id)) continue;
    const part: Component = { nodes: [], edges: [] };
    parts.push(part);
    owner.set(id, part);
    const queue = [id];
    for (let i = 0; i < queue.length; i++) {
      for (const next of neighbors.get(queue[i])!) {
        if (owner.has(next)) continue;
        owner.set(next, part);
        queue.push(next);
      }
    }
  }
  for (const node of nodes) owner.get(node.id)!.nodes.push(node);
  for (const edge of edges) {
    const part = owner.get(edge.source);
    if (part && owner.get(edge.target) === part) part.edges.push(edge);
  }
  return { parts, neighbors, owner };
}

export interface Box extends GraphPoint {
  halfWidth: number;
  halfHeight: number;
}

export function bounds(nodes: Component["nodes"], layout: GraphLayout): Box {
  let left = Infinity,
    right = -Infinity,
    top = Infinity,
    bottom = -Infinity;
  for (const { id } of nodes) {
    const point = layout.positions[id];
    if (!point) continue;
    const r = layout.radius[id];
    left = Math.min(left, point.x - r);
    right = Math.max(right, point.x + r);
    top = Math.min(top, point.y - r);
    bottom = Math.max(bottom, point.y + r);
  }
  return {
    x: (left + right) / 2,
    y: (top + bottom) / 2,
    halfWidth: (right - left) / 2,
    halfHeight: (bottom - top) / 2,
  };
}

export function translate(
  layout: GraphLayout,
  from: GraphPoint,
  to: GraphPoint
) {
  for (const p of Object.values(layout.positions)) {
    p.x += to.x - from.x;
    p.y += to.y - from.y;
  }
}

// Keep space for a short label and a clear gutter between independent scenes.
export function padded(box: Box): Box {
  return {
    ...box,
    halfWidth: box.halfWidth + 54,
    halfHeight: box.halfHeight + 32,
  };
}

// Walk rectangular rings around the primary component, alternating opposite
// sides. A component is moved as a single box, never into a hole in another.
export function packAround(
  primary: Box,
  fixed: Box[],
  additions: GraphLayout[]
) {
  const grid = new GraphGrid();
  const reserve = (b: Box) => grid.add(b.x, b.y, b.halfWidth, b.halfHeight);
  fixed.forEach((b) => reserve(padded(b)));
  const center = padded(primary);
  for (const layout of additions) {
    const box = padded(
      bounds(
        Object.keys(layout.positions).map((id) => ({ id })),
        layout
      )
    );
    const { halfWidth: w, halfHeight: h } = box;
    const trySlot = (dx: number, dy: number) => {
      const x = center.x + dx,
        y = center.y + dy;
      if (grid.overlaps(x, y, w, h)) return false;
      translate(layout, box, { x, y });
      grid.add(x, y, w, h);
      return true;
    };
    // Fill the two sides before adding height. Keep each strip symmetric
    // around the center even when it has an even number of boxes.
    const strip = (
      count: number,
      step: number,
      side: (offset: number) => boolean
    ) => {
      if (count % 2 && side(0)) return true;
      for (let i = 1 + (count % 2); i < count; i += 2) {
        if (side(i * step) || side(-i * step)) return true;
      }
      return false;
    };
    for (let ring = 0; ; ring++) {
      const x = center.halfWidth + w + 1 + ring * (2 * w + 1);
      const y = center.halfHeight + h + 1 + ring * (2 * h + 1);
      const rows = Math.max(1, Math.ceil(center.halfHeight / h)) + 2 * ring;
      if (strip(rows, h + 0.5, (dy) => trySlot(x, dy) || trySlot(-x, -dy)))
        break;
      const cols = Math.max(1, Math.floor(x / w));
      if (strip(cols, w + 0.5, (dx) => trySlot(dx, y) || trySlot(-dx, -y)))
        break;
    }
  }
}

export const TAU = Math.PI * 2;

// Alternate the angles of successive rings so long spokes run between
// shorter ones. Reserve larger angular gaps as the number of rings grows.
export function radialSlots(count: number, arc = TAU) {
  const rings = Math.ceil(Math.sqrt(count / ((30 * arc) / TAU)));
  const perRing = Math.ceil(count / rings);
  const step = arc / perRing;
  const start = Math.max(108, (count <= 15 ? 52 : 46) / step);
  return Array.from({ length: count }, (_, i) => {
    const ring = Math.floor(i / perRing);
    const angle = -arc / 2 + ((i % perRing) + (ring + 0.5) / rings) * step;
    return { angle, distance: start + ring * 82 };
  });
}
