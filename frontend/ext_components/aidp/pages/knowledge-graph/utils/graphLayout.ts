// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  AidpGraphEdge,
  AidpGraphNode,
} from "@/ext_components/aidp/shared/types/graph";

import { GraphGrid } from "./graphGrid";
import {
  bounds,
  components,
  packAround,
  radialSlots,
  type Component,
} from "./graphPacking";
import { growComponent } from "./graphGrowth";

export interface LayoutInput {
  previous: GraphLayout | null;
  nodes: Pick<AidpGraphNode, "id">[];
  edges: (Pick<AidpGraphEdge, "source" | "target"> &
    Partial<Pick<AidpGraphEdge, "relation">>)[];
  preferredIds?: string[];
}

export interface GraphPoint {
  x: number;
  y: number;
}

export interface GraphLayout {
  /** World width; the viewport can pan/zoom inside this space. */
  width: number;
  /** World height; the viewport can pan/zoom inside this space. */
  height: number;
  positions: Record<string, GraphPoint>;
  radius: Record<string, number>;
  /** Primary components for the initial camera. Manual fit always uses all nodes. */
  primaryIds?: string[];
  /** Community membership used for layout and the grouped view. */
  communities: Record<string, number>;
}

const WORLD_WIDTH = 2400;
const WORLD_HEIGHT = 1500;
const CONTENT_WIDTH = 820;
const CONTENT_HEIGHT = 560;
const MAX_ITERATIONS = 220;

// Search outward only when the local ring is full. Existing coordinates
// remain anchored when a high-degree node gains many neighbours.
function placeNear(
  grid: GraphGrid,
  point: GraphPoint,
  radius: number,
  id: string
) {
  const size = radius + 5;
  let x = point.x,
    y = point.y;
  if (grid.overlaps(x, y, size, size)) {
    const angle = seeded(id) * Math.PI * 2;
    for (let distance = size; ; distance += size * 1.5) {
      const slots = Math.max(12, Math.ceil((Math.PI * distance) / size));
      let found = false;
      for (let i = 0; i < slots; i++) {
        const a = angle + (2 * Math.PI * i) / slots;
        x = point.x + Math.cos(a) * distance;
        y = point.y + Math.sin(a) * distance;
        if (!grid.overlaps(x, y, size, size)) {
          found = true;
          break;
        }
      }
      if (found) break;
    }
  }
  grid.add(x, y, size, size);
  return { x, y };
}

/** Deterministic pseudo-random unit value used only for initial positions. */
const seeded = (value: string): number => {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return ((hash >>> 0) % 10000) / 10000;
};

/**
 * Deterministic label-propagation community detection.
 *
 * Nodes only adopt a neighbour label when it is strictly more common than
 * their own; this keeps two adjacent communities from collapsing into one.
 */
const detectCommunities = (
  nodes: LayoutInput["nodes"],
  edges: LayoutInput["edges"]
): Record<string, number> => {
  const labels = new Map<string, number>();
  const adjacency = new Map<string, string[]>();
  nodes.forEach((node, index) => {
    labels.set(node.id, index);
    adjacency.set(node.id, []);
  });
  for (const edge of edges) {
    if (!labels.has(edge.source) || !labels.has(edge.target)) continue;
    adjacency.get(edge.source)?.push(edge.target);
    adjacency.get(edge.target)?.push(edge.source);
  }

  // Let leaves join their hubs before labels propagate over bridges.
  const ordered = [...nodes].sort(
    (a, b) =>
      (adjacency.get(a.id)?.length ?? 0) - (adjacency.get(b.id)?.length ?? 0) ||
      a.id.localeCompare(b.id)
  );
  for (let iteration = 0; iteration < 16; iteration += 1) {
    let changed = false;
    for (const node of ordered) {
      const neighbours = adjacency.get(node.id) || [];
      if (neighbours.length === 0) continue;
      const counts = new Map<number, number>();
      for (const neighbour of neighbours) {
        const label = labels.get(neighbour);
        if (label === undefined) continue;
        counts.set(label, (counts.get(label) || 0) + 1);
      }
      const ownLabel = labels.get(node.id);
      if (ownLabel === undefined) continue;
      let bestLabel = ownLabel;
      let bestCount = counts.get(ownLabel) || 0;
      for (const [label, count] of counts) {
        if (
          count > bestCount ||
          (bestLabel !== ownLabel && count === bestCount && label < bestLabel)
        ) {
          bestLabel = label;
          bestCount = count;
        }
      }
      if (bestLabel !== ownLabel) {
        labels.set(node.id, bestLabel);
        changed = true;
      }
    }
    if (!changed) break;
  }

  const unique = Array.from(new Set(labels.values())).sort(
    (first, second) => first - second
  );
  const compact = new Map<number, number>();
  unique.forEach((label, index) => compact.set(label, index));
  const communities: Record<string, number> = {};
  for (const node of nodes) {
    const label = labels.get(node.id);
    communities[node.id] = label === undefined ? 0 : compact.get(label) || 0;
  }
  return communities;
};

const DOCUMENT_LINKS = new Set([
  "CHUNK_HOP",
  "cite",
  "implicit_cite",
  "has_version",
]);

const nodeRadius = (total: number, degree: number) =>
  Math.max(7.5, 15 - Math.log2(total) * 0.9) + Math.min(degree, 10) * 1.05;

// Only fold private leaves. Shared nodes and links between hubs stay in the
// force graph. The temporary radius reserves the entire star, not just its hub.
function layoutComponent(part: Component, total: number): GraphLayout {
  const { nodes, edges } = part;
  if (nodes.length < 7) return forceLayout(nodes, edges, total);
  const { neighbors } = components(part);
  const stars = new Map<string, string[]>();
  const leaves = new Set<string>();
  for (const [id, nearby] of neighbors) {
    if (nearby.size < 6) continue;
    const privateIds = Array.from(nearby).filter(
      (other) => neighbors.get(other)!.size === 1
    );
    if (privateIds.length < 6 || privateIds.length * 2 < nearby.size) continue;
    stars.set(id, privateIds.sort());
    privateIds.forEach((leaf) => leaves.add(leaf));
  }
  if (!stars.size) return forceLayout(nodes, edges, total);

  // Keep a single hub's separate arms on the outside even on first load.
  // With shared descendants the branches form a mesh, so use the solver.
  if (stars.size === 1) {
    const hub = Array.from(stars.keys())[0];
    const ring = neighbors.get(hub)!;
    if (ring.size + 1 < nodes.length && ring.size * 4 >= nodes.length) {
      const rest = components({
        nodes: nodes.filter((n) => n.id !== hub),
        edges,
      });
      const independent = rest.parts.every(
        (p) => p.nodes.filter((n) => ring.has(n.id)).length === 1
      );
      if (independent) {
        const core = {
          nodes: nodes.filter((n) => n.id === hub || ring.has(n.id)),
          edges: edges.filter((e) => e.source === hub || e.target === hub),
        };
        const layout = layoutComponent(core, total);
        growComponent(part, bounds(core.nodes, layout), layout, [], (piece) =>
          layoutComponent(piece, total)
        );
        return layout;
      }
    }
  }
  const rings = new Map<string, ReturnType<typeof radialSlots>>();
  const reserved = new Map<string, number>();
  for (const [id, ids] of stars) {
    const slots = radialSlots(ids.length);
    rings.set(id, slots);
    reserved.set(id, slots[slots.length - 1].distance + 32);
  }
  // Compaction can otherwise undo the weaker spring between two stars.
  // Allow one extra gutter per hub, irrespective of parallel link count.
  const separated = new Set<string>();
  for (const { source, target, relation } of edges) {
    if (
      source !== target &&
      relation &&
      DOCUMENT_LINKS.has(relation) &&
      stars.has(source) &&
      stars.has(target)
    ) {
      separated.add(source);
      separated.add(target);
    }
  }
  for (const id of separated) reserved.set(id, reserved.get(id)! + 28);
  const layout = forceLayout(
    nodes.filter((n) => !leaves.has(n.id)),
    edges.filter((e) => !leaves.has(e.source) && !leaves.has(e.target)),
    total,
    reserved
  );
  for (const [id, ids] of stars) {
    const center = layout.positions[id];
    layout.radius[id] = nodeRadius(total, neighbors.get(id)!.size);
    const slots = rings.get(id)!;
    ids.forEach((leaf, index) => {
      const { angle, distance } = slots[index];
      layout.positions[leaf] = {
        x: center.x + Math.cos(angle) * distance,
        y: center.y + Math.sin(angle) * distance,
      };
      layout.radius[leaf] = nodeRadius(total, 1);
      layout.communities[leaf] = layout.communities[id];
    });
  }
  return layout;
}

function forceLayout(
  nodes: LayoutInput["nodes"],
  edges: LayoutInput["edges"],
  total: number,
  reserved = new Map<string, number>()
): GraphLayout {
  const count = nodes.length;
  const positions: Record<string, GraphPoint> = {};
  const radius: Record<string, number> = {};
  const communities: Record<string, number> = {};
  if (count === 0) {
    return {
      width: WORLD_WIDTH,
      height: WORLD_HEIGHT,
      positions,
      radius,
      communities,
    };
  }

  const centerX = WORLD_WIDTH / 2;
  const centerY = WORLD_HEIGHT / 2;
  const degree: Record<string, number> = {};
  for (const edge of edges) {
    degree[edge.source] = (degree[edge.source] || 0) + 1;
    degree[edge.target] = (degree[edge.target] || 0) + 1;
  }

  const communityOf = detectCommunities(nodes, edges);
  Object.assign(communities, communityOf);
  const communityIds = Array.from(new Set(Object.values(communityOf))).sort(
    (first, second) => first - second
  );
  const centers: Record<number, GraphPoint> = {};
  if (communityIds.length === 1) {
    centers[communityIds[0]] = { x: centerX, y: centerY };
  } else {
    // A compact grid keeps communities near the middle instead of arranging
    // them on a wide ring, which previously left a large empty centre.
    const columns = Math.ceil(Math.sqrt(communityIds.length));
    const rows = Math.ceil(communityIds.length / columns);
    const spacingX = 220;
    const spacingY = 90;
    communityIds.forEach((communityId, index) => {
      const column = index % columns;
      const row = Math.floor(index / columns);
      centers[communityId] = {
        x: centerX + (column - (columns - 1) / 2) * spacingX,
        y: centerY + (row - (rows - 1) / 2) * spacingY,
      };
    });
  }

  nodes.forEach((node, index) => {
    const communityId = communityOf[node.id] ?? 0;
    const center = centers[communityId] || { x: centerX, y: centerY };
    const angle = (2 * Math.PI * index) / count + seeded(node.id) * 0.55;
    const distance = 30 + seeded(`${node.id}:r`) * 95;
    positions[node.id] = {
      x: center.x + Math.cos(angle) * distance,
      y: center.y + Math.sin(angle) * distance,
    };
    // Base radius shrinks as the graph grows; degree adds emphasis so hubs
    // remain readable when several hundred nodes are loaded.
    radius[node.id] =
      reserved.get(node.id) ?? nodeRadius(total, degree[node.id] || 0);
  });

  if (count === 1) {
    positions[nodes[0].id] = { x: centerX, y: centerY };
    radius[nodes[0].id] = total === 1 ? 18 : nodeRadius(total, 1);
    return {
      width: WORLD_WIDTH,
      height: WORLD_HEIGHT,
      positions,
      radius,
      communities,
    };
  }

  const ideal = Math.sqrt((CONTENT_WIDTH * CONTENT_HEIGHT) / count) * 0.9;
  let temperature = 70;

  // Resolve string IDs once, outside the O(iterations * nodes²) loop.
  const displacement: Record<string, GraphPoint> = {};
  const particles = nodes.map(({ id }) => {
    const move = { x: 0, y: 0 };
    displacement[id] = move;
    return {
      id,
      move,
      position: positions[id],
      degree: degree[id] || 0,
      radius: radius[id] || 12,
    };
  });
  // Document links should not pull two populated neighborhoods into one.
  // Keep the original strength on leaves and within a community.
  const springs = edges.map(({ source, target, relation }) => ({
    source,
    target,
    strength:
      relation &&
      DOCUMENT_LINKS.has(relation) &&
      (degree[source] > 1 || reserved.has(source)) &&
      (degree[target] > 1 || reserved.has(target)) &&
      (communityOf[source] !== communityOf[target] ||
        reserved.has(source) ||
        reserved.has(target))
        ? 0.32
        : 1,
  }));
  const iterations = Math.min(
    MAX_ITERATIONS,
    Math.max(48, Math.round(90000 / count))
  );
  const cooling = Math.pow(0.97, MAX_ITERATIONS / iterations);
  for (let step = 0; step < iterations; step += 1) {
    for (const { move } of particles) {
      move.x = 0;
      move.y = 0;
    }

    // Repulsion between every pair. Degree-heavy nodes get a little more room.
    for (let firstIndex = 0; firstIndex < count; firstIndex += 1) {
      const first = particles[firstIndex];
      const firstPosition = first.position;
      for (
        let secondIndex = firstIndex + 1;
        secondIndex < count;
        secondIndex += 1
      ) {
        const second = particles[secondIndex];
        const secondPosition = second.position;
        let dx = firstPosition.x - secondPosition.x;
        let dy = firstPosition.y - secondPosition.y;
        let distance = Math.sqrt(dx * dx + dy * dy);
        if (distance < 0.01) {
          dx = 0.01 + seeded(`${first.id}:${second.id}`) * 0.02;
          dy = 0.01;
          distance = Math.sqrt(dx * dx + dy * dy);
        }
        const weight =
          0.75 + Math.min(first.degree + second.degree, 12) * 0.045;
        const force = (ideal * ideal * 1.15 * weight) / distance;
        const fx = (dx / distance) * force;
        const fy = (dy / distance) * force;
        first.move.x += fx;
        first.move.y += fy;
        second.move.x -= fx;
        second.move.y -= fy;
      }
    }

    // Attraction along edges; weaker than the repulsion so clusters survive.
    for (const edge of springs) {
      const source = positions[edge.source];
      const target = positions[edge.target];
      if (!source || !target) continue;
      const dx = source.x - target.x;
      const dy = source.y - target.y;
      const distance = Math.max(0.01, Math.sqrt(dx * dx + dy * dy));
      const force = (edge.strength * (distance * distance)) / (ideal * 2.8);
      const fx = (dx / distance) * force;
      const fy = (dy / distance) * force;
      displacement[edge.source].x -= fx;
      displacement[edge.source].y -= fy;
      displacement[edge.target].x += fx;
      displacement[edge.target].y += fy;
    }

    // Community gravity keeps related nodes close to their community centre.
    for (const node of nodes) {
      const communityId = communityOf[node.id] ?? 0;
      const center = centers[communityId] || { x: centerX, y: centerY };
      displacement[node.id].x += (center.x - positions[node.id].x) * 0.07;
      displacement[node.id].y += (center.y - positions[node.id].y) * 0.07;
      displacement[node.id].x += (centerX - positions[node.id].x) * 0.004;
      displacement[node.id].y += (centerY - positions[node.id].y) * 0.004;
    }

    for (const node of nodes) {
      const move = displacement[node.id];
      const length = Math.max(
        0.01,
        Math.sqrt(move.x * move.x + move.y * move.y)
      );
      const stepLength = Math.min(length, temperature);
      const next = positions[node.id];
      next.x += (move.x / length) * stepLength;
      next.y += (move.y / length) * stepLength;
      // Gravity keeps the simulation centred. Clipping here flattens
      // unrelated particles onto a shared line along the boundary.
    }
    temperature *= cooling;
  }

  // Compact the final result into a consistent central area. This is what makes
  // the graph feel concentrated instead of scattered across the whole world.
  let minX = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (const node of nodes) {
    const position = positions[node.id];
    const nodeRadius = radius[node.id] || 14;
    minX = Math.min(minX, position.x - nodeRadius);
    maxX = Math.max(maxX, position.x + nodeRadius);
    minY = Math.min(minY, position.y - nodeRadius);
    maxY = Math.max(maxY, position.y + nodeRadius);
  }
  const width = Math.max(1, maxX - minX);
  const height = Math.max(1, maxY - minY);
  // Leave space for other components and avoid squeezing large graphs into
  // the same footprint as a small preview. The viewport fits the final bounds.
  const footprint = Math.max(
    Math.sqrt(count / 160),
    total === count ? 1 : Math.min(1, Math.sqrt(count / 54))
  );
  const scale = Math.min(
    1.6,
    footprint * Math.min(CONTENT_WIDTH / width, CONTENT_HEIGHT / height)
  );
  const sourceCenterX = (minX + maxX) / 2;
  const sourceCenterY = (minY + maxY) / 2;
  for (const node of nodes) {
    const position = positions[node.id];
    position.x = centerX + (position.x - sourceCenterX) * scale;
    position.y = centerY + (position.y - sourceCenterY) * scale;
  }

  // Collision relaxation: the force layout can still leave high-degree nodes
  // overlapping after the compact normalisation. Push circles apart directly so
  // "城市防汛" and similar adjacent nodes never sit on top of each other.
  const MIN_GAP = 12;
  for (let iteration = 0; iteration < (count > 400 ? 12 : 90); iteration += 1) {
    let moved = false;
    for (let firstIndex = 0; firstIndex < count; firstIndex += 1) {
      const first = particles[firstIndex];
      const firstPosition = first.position;
      const firstRadius = first.radius;
      for (
        let secondIndex = firstIndex + 1;
        secondIndex < count;
        secondIndex += 1
      ) {
        const second = particles[secondIndex];
        const secondPosition = second.position;
        const secondRadius = second.radius;
        let dx = secondPosition.x - firstPosition.x;
        let dy = secondPosition.y - firstPosition.y;
        let distance = Math.sqrt(dx * dx + dy * dy);
        const minDistance = firstRadius + secondRadius + MIN_GAP;
        if (distance >= minDistance) continue;
        if (distance < 0.01) {
          dx = 0.01 + seeded(`${first.id}:${second.id}`) * 0.02;
          dy = 0.01;
          distance = Math.sqrt(dx * dx + dy * dy);
        }
        const push = (minDistance - distance) / 2 + 0.1;
        const unitX = dx / distance;
        const unitY = dy / distance;
        firstPosition.x -= unitX * push;
        firstPosition.y -= unitY * push;
        secondPosition.x += unitX * push;
        secondPosition.y += unitY * push;
        moved = true;
      }
    }
    if (!moved) break;
  }

  const occupied = new GraphGrid();
  for (const { id, position, radius: r } of particles) {
    positions[id] = placeNear(occupied, position, r, id);
  }

  return {
    width: WORLD_WIDTH,
    height: WORLD_HEIGHT,
    positions,
    radius,
    communities,
  };
}

export const layoutGraph = (
  nodes: LayoutInput["nodes"],
  edges: LayoutInput["edges"],
  preferredIds: string[] = []
) => extendGraphLayout(null, nodes, edges, preferredIds);

/** Both first load and incremental updates pack whole connected components. */
export function extendGraphLayout(
  previous: GraphLayout | null,
  nodes: LayoutInput["nodes"],
  edges: LayoutInput["edges"],
  preferredIds: string[] = []
): GraphLayout {
  if (!nodes.length) return forceLayout(nodes, edges, 0);
  const { parts, owner } = components({ nodes, edges });
  const preferred = new Set(
    preferredIds.map((id) => owner.get(id)).filter((p) => p !== undefined)
  );
  parts.sort(
    (a, b) =>
      Number(preferred.has(b)) - Number(preferred.has(a)) ||
      b.nodes.length - a.nodes.length
  );
  const result: GraphLayout = {
    width: WORLD_WIDTH,
    height: WORLD_HEIGHT,
    positions: {},
    radius: {},
    communities: {},
  };
  if (nodes.length > 1500) {
    // Keep large components disjoint. BFS around the highest-degree vertex
    // gives a stable order without the quadratic force and routing passes.
    const { neighbors } = components({ nodes, edges });
    const width = 110 * Math.sqrt(nodes.length);
    let x = 0,
      y = 0,
      row = 0;
    for (const part of parts) {
      const side = 88 * Math.sqrt(part.nodes.length) + 52;
      if (x && x + side > width) {
        x = 0;
        y += row;
        row = 0;
      }
      const hub = part.nodes.reduce((a, b) =>
        neighbors.get(a.id)!.size >= neighbors.get(b.id)!.size ? a : b
      );
      const queue = [hub.id],
        seen = new Set(queue);
      for (let j = 0; j < queue.length; j++) {
        const id = queue[j],
          angle = j * 2.39996323,
          r = 43 * Math.sqrt(j);
        result.positions[id] = {
          x: x + side / 2 + Math.cos(angle) * r,
          y: y + side / 2 + Math.sin(angle) * r,
        };
        result.radius[id] = j ? 13 : 19;
        for (const next of neighbors.get(id)!)
          if (!seen.has(next)) {
            seen.add(next);
            queue.push(next);
          }
      }
      x += side;
      row = Math.max(row, side);
    }
    result.communities = detectCommunities(nodes, edges);
    return result;
  }
  const fixed = new Map<Component, ReturnType<typeof bounds>>();
  if (previous) {
    for (const part of parts) {
      for (const { id } of part.nodes) {
        if (!previous.positions[id]) continue;
        result.positions[id] = previous.positions[id];
        result.radius[id] = previous.radius[id];
      }
      if (part.nodes.some((n) => result.positions[n.id]))
        fixed.set(part, bounds(part.nodes, result));
    }
  }
  const fresh = parts.filter((part) => !fixed.has(part));
  const arrange = (part: Component) => layoutComponent(part, nodes.length);
  for (const [part, box] of fixed) {
    if (part.nodes.every((n) => result.positions[n.id])) continue;
    growComponent(
      part,
      box,
      result,
      Array.from(fixed.values()).filter((other) => other !== box),
      arrange
    );
    fixed.set(part, bounds(part.nodes, result));
  }
  const pending = fresh.map(arrange);
  const add = (layout: GraphLayout) => {
    Object.assign(result.positions, layout.positions);
    Object.assign(result.radius, layout.radius);
  };
  if (!fixed.size) {
    add(pending.shift()!);
    fixed.set(parts[0], bounds(parts[0].nodes, result));
  }
  if (pending.length) {
    packAround(fixed.values().next().value!, [...fixed.values()], pending);
    pending.forEach(add);
  }
  result.communities = detectCommunities(nodes, edges);
  if (
    parts.length > 1 &&
    (preferred.size ||
      (parts[0].nodes.length >= 6 &&
        parts[0].nodes.length >= 2 * parts[1].nodes.length))
  ) {
    const targets = preferred.size ? [...preferred] : [parts[0]];
    result.primaryIds = targets.flatMap((part) => part.nodes.map((n) => n.id));
  }
  return result;
}
