// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { AidpGraphEdge } from "@/ext_components/aidp/shared/types/graph";
import { GraphGrid } from "./graphGrid";
import type { GraphLayout, GraphPoint } from "./graphLayout";

type Link = Pick<AidpGraphEdge, "source" | "target" | "id">;
type Geometry = Pick<GraphLayout, "positions" | "radius">;
interface Obstacle extends GraphPoint {
  id: string;
  radius: number;
}
interface Segment {
  control: GraphPoint;
  end: GraphPoint;
}
export interface EdgeRoute<T extends Link = AidpGraphEdge> {
  edge: T;
  start: GraphPoint;
  segments: Segment[];
  path: string;
}
export interface RoutingInput extends Geometry {
  ids: string[];
  edges: Link[];
}

const GAP = 4;
const mid = (a: GraphPoint, b: GraphPoint) => ({
  x: (a.x + b.x) / 2,
  y: (a.y + b.y) / 2,
});
const polar = (a: GraphPoint, angle: number, distance: number) => ({
  x: a.x + Math.cos(angle) * distance,
  y: a.y + Math.sin(angle) * distance,
});

function route<T extends Link>(
  edge: T,
  start: GraphPoint,
  segments: Segment[]
): EdgeRoute<T> {
  let path = `M${start.x} ${start.y}`;
  for (const { control, end } of segments) {
    path += ` Q${control.x} ${control.y} ${end.x} ${end.y}`;
  }
  return { edge, start, segments, path };
}

// Subdivide until the chord is within a fraction of a world unit of the
// actual curve. Expand the collision test by that error to avoid false gaps.
function blocked(
  grid: GraphGrid<Obstacle>,
  edge: Link,
  start: GraphPoint,
  control: GraphPoint,
  end: GraphPoint,
  clearance = GAP
): boolean {
  const center = mid(start, end);
  const error = Math.hypot(control.x - center.x, control.y - center.y) / 2;
  if (error > 0.4) {
    const p = mid(start, control),
      q = mid(control, end),
      m = mid(p, q);
    return (
      blocked(grid, edge, start, p, m, clearance) ||
      blocked(grid, edge, m, q, end, clearance)
    );
  }
  const dx = end.x - start.x,
    dy = end.y - start.y;
  const length2 = dx * dx + dy * dy;
  return grid.overlaps(
    center.x,
    center.y,
    Math.abs(dx) / 2 + error,
    Math.abs(dy) / 2 + error,
    (node) => {
      if (node.id === edge.source || node.id === edge.target) return false;
      const x = node.x - start.x,
        y = node.y - start.y;
      const t = Math.min(1, Math.max(0, (x * dx + y * dy) / (length2 || 1)));
      return (
        (x - t * dx) ** 2 + (y - t * dy) ** 2 <
        (node.radius + clearance + error) ** 2
      );
    }
  );
}

// If a single bend cannot pass, detour only along the obstructed intervals
// of the chord. The layout leaves >=10 units between circles, so their
// expanded outlines are disjoint. Use short tangent arcs around each outline.
function detour(
  edge: Link,
  grid: GraphGrid<Obstacle>,
  start: GraphPoint,
  end: GraphPoint
) {
  const dx = end.x - start.x,
    dy = end.y - start.y;
  const length = Math.hypot(dx, dy);
  const center = mid(start, end);
  const hits = new Map<
    string,
    { node: Obstacle; along: number; side: number; radius: number }
  >();
  grid.overlaps(
    center.x,
    center.y,
    Math.abs(dx) / 2,
    Math.abs(dy) / 2,
    (node) => {
      if (
        node.id === edge.source ||
        node.id === edge.target ||
        hits.has(node.id)
      )
        return false;
      const x = node.x - start.x,
        y = node.y - start.y;
      const along = (x * dx + y * dy) / length;
      const side = (y * dx - x * dy) / length;
      const radius = node.radius + GAP;
      if (along > 0 && along < length && Math.abs(side) < radius)
        hits.set(node.id, { node, along, side, radius });
      return false;
    }
  );
  const segments: Segment[] = [];
  let cursor = start;
  const lineTo = (point: GraphPoint) => {
    segments.push({ control: mid(cursor, point), end: point });
    cursor = point;
  };
  const heading = Math.atan2(dy, dx);
  const intervals = [...hits.values()]
    .sort((a, b) => a.along - b.along)
    .map((hit) => {
      const half = Math.sqrt(hit.radius ** 2 - hit.side ** 2);
      return { ...hit, half, entry: hit.along - half, exit: hit.along + half };
    });
  for (const [
    index,
    { node, side, radius, half, entry, exit },
  ] of intervals.entries()) {
    const sign = side > 0 ? -1 : 1;
    let sweep = Math.acos(Math.abs(side) / radius);
    // Blend the straight portions into the outline tangentially when both
    // shoulders are free. In a tight gap keep the original outline instead.
    const room = Math.min(
      radius,
      (entry - (intervals[index - 1]?.exit ?? 0)) * 0.45,
      ((intervals[index + 1]?.entry ?? length) - exit) * 0.45
    );
    let exitCurve: Segment | undefined;
    if (room > 1) {
      const run = half + room / 2;
      const tangent =
        Math.atan2(run, Math.abs(side)) -
        Math.acos(radius / Math.hypot(run, side));
      const before = polar(start, heading, entry - room),
        after = polar(start, heading, exit + room);
      const p = polar(start, heading, entry - room / 2),
        q = polar(start, heading, exit + room / 2);
      const enterArc = polar(
        node,
        heading + sign * (Math.PI / 2 + tangent),
        radius
      );
      const leaveArc = polar(
        node,
        heading + sign * (Math.PI / 2 - tangent),
        radius
      );
      if (
        !blocked(grid, edge, before, p, enterArc, GAP - 1) &&
        !blocked(grid, edge, leaveArc, q, after, GAP - 1)
      ) {
        lineTo(before);
        segments.push({ control: p, end: enterArc });
        cursor = enterArc;
        exitCurve = { control: q, end: after };
        sweep = tangent;
      }
    }
    const count = Math.ceil((sweep * 6) / Math.PI);
    const step = (-sign * 2 * sweep) / count;
    let angle = heading + sign * (Math.PI / 2 + sweep);
    if (!exitCurve) lineTo(polar(node, angle, radius));
    for (let i = 0; i < count; i++) {
      const control = polar(
        node,
        angle + step / 2,
        radius / Math.cos(step / 2)
      );
      angle += step;
      cursor = polar(node, angle, radius);
      segments.push({ control, end: cursor });
    }
    if (exitCurve) {
      segments.push(exitCurve);
      cursor = exitCurve.end;
    }
  }
  lineTo(end);
  return segments;
}

function loop<T extends Link>(
  edge: T,
  grid: GraphGrid<Obstacle>,
  a: Obstacle,
  index: number
) {
  // Rotate a loop away from neighbours, shrinking it only if all sides are busy.
  for (const size of [76 + index * 22, 42, 16, 6]) {
    for (let i = 0; i < 12; i++) {
      // Stagger the starting angle so crowded self-loops cannot collapse
      // onto the same candidate when both need a smaller radius.
      const angle =
        index * Math.PI * (3 - Math.sqrt(5)) + (i * Math.PI) / 6 - Math.PI / 2;
      const spread = Math.min(0.86, Math.sqrt(size / (a.radius + size)));
      const start = polar(a, angle - spread, a.radius + 2);
      const end = polar(a, angle + spread, a.radius + 4);
      const control = polar(a, angle, a.radius + size);
      if (!blocked(grid, edge, start, control, end))
        return route(edge, start, [{ control, end }]);
    }
  }
  const start = polar(a, 0, a.radius + 2);
  return route(edge, start, [
    { control: polar(a, 0.3, a.radius + 5), end: polar(a, 0.6, a.radius + 3) },
  ]);
}

// Keep parallel and reciprocal edges in separate lanes. For a single edge,
// prefer the original straight line, then test progressively larger bends.
function connect<T extends Link>(
  edge: T,
  grid: GraphGrid<Obstacle>,
  a: Obstacle,
  b: Obstacle,
  lane: number,
  parallel: boolean,
  sideHints: Map<string, GraphPoint>
) {
  const dx = b.x - a.x,
    dy = b.y - a.y;
  const length = Math.hypot(dx, dy);
  const normal = { x: -dy / length, y: dx / length };
  const center = mid(a, b);
  const heading = Math.atan2(dy, dx);
  const from = polar(a, heading, a.radius + 2);
  const to = polar(b, heading, -(b.radius + 4));
  const straight = mid(from, to);
  if (!lane && !blocked(grid, edge, from, straight, to))
    return route(edge, from, [{ control: straight, end: to }]);
  // The centre lane of an odd-sized group must not borrow a neighbour's arc.
  if (!lane && parallel) return route(edge, from, detour(edge, grid, from, to));
  // When interleaved chords are collinear, send the next arc to the other side.
  const hint = sideHints.get(a.id) ?? sideHints.get(b.id);
  const sign = hint
    ? hint.x * normal.x + hint.y * normal.y > 0
      ? -1
      : 1
    : dx < 0 || (dx === 0 && dy < 0)
      ? -1
      : 1;
  const offsets = lane
    ? [lane, lane + 12, lane - 12]
    : [24, -24, 48, -48, 72, -72, 108, -108].map((n) => n * sign);
  for (const offset of offsets) {
    const control = {
      x: center.x + normal.x * offset,
      y: center.y + normal.y * offset,
    };
    const start = polar(
      a,
      Math.atan2(control.y - a.y, control.x - a.x),
      a.radius + 2
    );
    const end = polar(
      b,
      Math.atan2(control.y - b.y, control.x - b.x),
      b.radius + 4
    );
    if (blocked(grid, edge, start, control, end)) continue;
    return route(edge, start, [{ control, end }]);
  }
  if (!lane) return route(edge, from, detour(edge, grid, from, to));

  // Split blocked parallel links at separate waypoints. Slide along the
  // chord to find a gap without moving adjacent lanes onto the same path.
  const waypoint = {
    x: center.x + normal.x * lane * 0.8,
    y: center.y + normal.y * lane * 0.8,
  };
  for (let shift = 0; shift <= length / 3; shift += 2) {
    const p = polar(waypoint, heading, shift);
    if (
      grid.overlaps(
        p.x,
        p.y,
        0,
        0,
        (n) => Math.hypot(n.x - p.x, n.y - p.y) < n.radius + GAP
      )
    )
      continue;
    const start = polar(a, Math.atan2(p.y - a.y, p.x - a.x), a.radius + 2);
    const end = polar(b, Math.atan2(p.y - b.y, p.x - b.x), b.radius + 4);
    return route(edge, start, [
      ...detour(edge, grid, start, p),
      ...detour(edge, grid, p, end),
    ]);
  }
  return route(edge, from, detour(edge, grid, from, to));
}

// Cached arcs still determine which side is free for a newly added edge.
function rememberBend(
  grid: GraphGrid<Obstacle>,
  a: Obstacle,
  b: Obstacle,
  segments: Segment[],
  hints: Map<string, GraphPoint>
) {
  if (segments.length !== 1 || a === b) return;
  const center = mid(a, b);
  const dx = b.x - a.x,
    dy = b.y - a.y;
  const bend = {
    x: segments[0].control.x - center.x,
    y: segments[0].control.y - center.y,
  };
  if (Math.abs(dx * bend.y - dy * bend.x) < 0.01) return;
  const length = Math.hypot(dx, dy);
  grid.overlaps(
    center.x,
    center.y,
    Math.abs(dx) / 2,
    Math.abs(dy) / 2,
    (node) => {
      const cross = (node.y - a.y) * dx - (node.x - a.x) * dy;
      if (
        node !== a &&
        node !== b &&
        Math.abs(cross) < (node.radius + GAP) * length
      )
        hints.set(node.id, bend);
      return false;
    }
  );
}

function affected(changed: GraphGrid, { start, segments }: EdgeRoute<Link>) {
  let left = start.x,
    right = start.x,
    top = start.y,
    bottom = start.y;
  for (const { control, end } of segments) {
    left = Math.min(left, control.x, end.x);
    right = Math.max(right, control.x, end.x);
    top = Math.min(top, control.y, end.y);
    bottom = Math.max(bottom, control.y, end.y);
  }
  return changed.overlaps(
    (left + right) / 2,
    (top + bottom) / 2,
    (right - left) / 2,
    (bottom - top) / 2
  );
}

// One cache per canvas/worker. Compare visible geometry, including both the
// old and new footprints of moved nodes. A new obstacle can block an old edge
// even when neither endpoint changed.
export function createEdgeRouter<T extends Link = AidpGraphEdge>() {
  let previous = new Map<string, Obstacle>();
  let cache = new Map<string, EdgeRoute<T>[]>();
  return (
    edges: T[],
    layout: Geometry,
    visibleIds = Object.keys(layout.positions)
  ) => {
    const obstacles = new Map<string, Obstacle>();
    const grid = new GraphGrid<Obstacle>(),
      changed = new GraphGrid();
    const mark = (node: Obstacle) => {
      const r = node.radius + GAP + 1;
      changed.add(node.x, node.y, r, r);
    };
    for (const id of visibleIds) {
      const p = layout.positions[id];
      if (!p) continue;
      const radius = layout.radius[id] || 14;
      const node = { id, x: p.x, y: p.y, radius };
      obstacles.set(id, node);
      grid.add(p.x, p.y, radius + GAP, radius + GAP, node);
      const old = previous.get(id);
      if (
        cache.size &&
        (!old || old.x !== p.x || old.y !== p.y || old.radius !== radius)
      ) {
        mark(node);
        if (old) mark(old);
      }
    }
    for (const [id, node] of previous) if (!obstacles.has(id)) mark(node);

    const pairs = new Map<string, T[]>();
    for (const edge of edges) {
      const key = JSON.stringify([edge.source, edge.target].sort());
      const group = pairs.get(key);
      if (group) group.push(edge);
      else pairs.set(key, [edge]);
    }
    const next = new Map<string, EdgeRoute<T>[]>();
    const sideHints = new Map<string, GraphPoint>();
    const routes: EdgeRoute<T>[] = [];
    for (const [key, group] of pairs) {
      const prior = cache.get(key);
      const reuse = prior?.length === group.length;
      const result: EdgeRoute<T>[] = [];
      group.forEach((edge, index) => {
        const a = obstacles.get(edge.source),
          b = obstacles.get(edge.target);
        if (!a || !b) return;
        const old = reuse ? prior[index] : undefined;
        if (
          old &&
          old.edge.source === edge.source &&
          old.edge.id === edge.id &&
          !affected(changed, old)
        ) {
          result.push(old.edge === edge ? old : { ...old, edge });
        } else {
          const lane =
            (index - (group.length - 1) / 2) *
            50 *
            (edge.source > edge.target ? -1 : 1);
          result.push(
            a.x === b.x && a.y === b.y
              ? loop(edge, grid, a, index)
              : connect(edge, grid, a, b, lane, group.length > 1, sideHints)
          );
        }
        if (group.length === 1)
          rememberBend(grid, a, b, result[0].segments, sideHints);
      });
      next.set(key, result);
      routes.push(...result);
    }
    previous = obstacles;
    cache = next;
    return routes;
  };
}

export function routeEdges(
  edges: AidpGraphEdge[],
  layout: Geometry,
  visibleIds?: string[]
) {
  return createEdgeRouter()(edges, layout, visibleIds);
}
