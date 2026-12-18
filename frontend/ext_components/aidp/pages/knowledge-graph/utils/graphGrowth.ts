// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { GraphGrid } from "./graphGrid";
import type { GraphLayout, GraphPoint } from "./graphLayout";
import {
  bounds,
  components,
  padded,
  radialSlots,
  TAU,
  translate,
  type Box,
  type Component,
} from "./graphPacking";

// Only search in the outward half-plane for a peripheral branch. For a bridge
// with several anchors the midpoint is a better starting point than a sector.
function freeSpot(
  grid: GraphGrid,
  anchor: GraphPoint,
  w: number,
  h: number,
  angle: number,
  start: number,
  outward?: number
) {
  const step = Math.max(30, Math.min(w, h));
  for (let d = start; ; d += step) {
    const slots = Math.max(12, Math.ceil((TAU * d) / step));
    for (let i = 0; i < slots; i++) {
      const a = angle + ((i % 2 ? 1 : -1) * Math.ceil(i / 2) * TAU) / slots;
      if (outward !== undefined && Math.cos(a - outward) < 0.35) continue;
      const x = anchor.x + Math.cos(a) * d,
        y = anchor.y + Math.sin(a) * d;
      if (!grid.overlaps(x, y, w, h)) return { x, y };
      if (!d) break;
    }
  }
}

// Work on the induced graph of new nodes. A chain or a cluster that enters
// through one old node moves together instead of scattering around its parent.
export function growComponent(
  part: Component,
  center: Box,
  result: GraphLayout,
  otherBoxes: Box[],
  arrange: (part: Component) => GraphLayout
) {
  const { positions, radius } = result;
  const grid = new GraphGrid();
  for (const b of otherBoxes) {
    const box = padded(b);
    grid.add(box.x, box.y, box.halfWidth, box.halfHeight);
  }
  const added = part.nodes.filter(({ id }) => !positions[id]);
  for (const { id } of part.nodes) {
    const p = positions[id];
    if (p) grid.add(p.x, p.y, radius[id] + 6, radius[id] + 6);
  }
  const { parts, owner } = components({ nodes: added, edges: part.edges });
  const anchors = new Map(parts.map((p) => [p, new Set<string>()]));
  const entries = new Map<Component, string | null>();
  const existingNeighbors = new Map<string, Set<string>>();
  for (const { source, target } of part.edges) {
    if (positions[source] && positions[target]) {
      for (const [id, other] of [
        [source, target],
        [target, source],
      ]) {
        if (!existingNeighbors.has(id)) existingNeighbors.set(id, new Set());
        existingNeighbors.get(id)!.add(other);
      }
      continue;
    }
    const [root, entry] = positions[source]
      ? [source, target]
      : [target, source];
    const piece = owner.get(entry);
    if (!positions[root] || !piece) continue;
    anchors.get(piece)!.add(root);
    if (!entries.has(piece)) entries.set(piece, entry);
    else if (entries.get(piece) !== entry) entries.set(piece, null);
  }

  const branches = new Map<string, Component[]>();
  for (const piece of parts) {
    const roots = [...anchors.get(piece)!];
    if (roots.length === 1) {
      const list = branches.get(roots[0]) ?? [];
      list.push(piece);
      branches.set(roots[0], list);
      continue;
    }
    const mid = { x: 0, y: 0 };
    for (const id of roots) {
      mid.x += positions[id].x / roots.length;
      mid.y += positions[id].y / roots.length;
    }
    place(piece, mid, 0, 0);
  }
  for (const [id, group] of branches) {
    const origin = positions[id];
    const dx = origin.x - center.x,
      dy = origin.y - center.y;
    const outward =
      Math.hypot(dx, dy) >
      Math.max(28, Math.min(center.halfWidth, center.halfHeight) * 0.22)
        ? Math.atan2(dy, dx)
        : undefined;
    const slots = radialSlots(
      group.length,
      outward === undefined ? TAU : Math.PI * 0.66
    );
    group.sort(
      (a, b) =>
        b.nodes.length - a.nodes.length ||
        a.nodes[0].id.localeCompare(b.nodes[0].id)
    );
    // Don't plant a subtree or a new ring inside existing spokes.
    const degree = existingNeighbors.get(id)?.size ?? 0;
    const hub =
      degree >= 6 && degree * 2 >= part.nodes.length - added.length - 1;
    const boundary = Math.max(center.halfWidth, center.halfHeight) + 36;
    group.forEach((piece, index) => {
      const slot = slots[index];
      const distance =
        outward === undefined && (hub || piece.nodes.length > 1)
          ? Math.max(slot.distance, boundary)
          : slot.distance;
      place(piece, origin, (outward ?? 0) + slot.angle, distance, outward);
    });
  }

  function place(
    piece: Component,
    anchor: GraphPoint,
    angle: number,
    distance: number,
    outward?: number
  ) {
    const layout = arrange(piece);
    let box = bounds(piece.nodes, layout);
    // Point the attachment end of a chain toward its parent. A rigid rotation
    // keeps all distances inside the branch unchanged.
    const entryId = entries.get(piece);
    if (distance && entryId && piece.nodes.length > 1) {
      const entry = layout.positions[entryId];
      const turn = angle - Math.atan2(box.y - entry.y, box.x - entry.x);
      const c = Math.cos(turn),
        s = Math.sin(turn);
      for (const point of Object.values(layout.positions)) {
        const x = point.x - box.x,
          y = point.y - box.y;
        point.x = box.x + c * x - s * y;
        point.y = box.y + s * x + c * y;
      }
      box = bounds(piece.nodes, layout);
    }
    const pad = piece.nodes.length > 1 ? 20 : 6;
    const w = box.halfWidth + pad,
      h = box.halfHeight + pad;
    const start = distance ? distance + Math.hypot(w, h) - 30 : 0;
    const spot = freeSpot(grid, anchor, w, h, angle, start, outward);
    translate(layout, box, spot);
    grid.add(spot.x, spot.y, w, h);
    Object.assign(positions, layout.positions);
    Object.assign(radius, layout.radius);
  }
}
