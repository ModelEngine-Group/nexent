// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  AidpGraphEdge,
  AidpGraphNode,
} from "@/ext_components/aidp/shared/types/graph";

import { GraphGrid } from "./graphGrid";

export interface LayoutInput {
  previous: GraphLayout | null;
  nodes: Pick<AidpGraphNode, "id">[];
  edges: Pick<AidpGraphEdge, "source" | "target">[];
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
  id: string,
  start = 0
) {
  const size = radius + 5;
  let x = point.x,
    y = point.y;
  if (start || grid.overlaps(x, y, size, size)) {
    const angle = seeded(id) * Math.PI * 2;
    for (let distance = start || size; ; distance += size * 1.5) {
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

// Components are independent of the communities used by the grouped view.
// Traverse both directions, keeping the input order within each component.
export const layoutGraph = (
  nodes: LayoutInput["nodes"],
  edges: LayoutInput["edges"]
): GraphLayout => {
  const adjacency = new Map(nodes.map(({ id }) => [id, [] as string[]]));
  for (const { source, target } of edges) {
    if (!adjacency.has(source) || !adjacency.has(target)) continue;
    adjacency.get(source)!.push(target);
    adjacency.get(target)!.push(source);
  }
  const owner = new Map<string, number>();
  const parts: Pick<LayoutInput, "nodes" | "edges">[] = [];
  for (const { id } of nodes) {
    if (owner.has(id)) continue;
    const index = parts.length;
    parts.push({ nodes: [], edges: [] });
    const queue = [id];
    owner.set(id, index);
    for (let i = 0; i < queue.length; i++) {
      for (const other of adjacency.get(queue[i])!) {
        if (owner.has(other)) continue;
        queue.push(other);
        owner.set(other, index);
      }
    }
  }
  if (parts.length < 2) return layoutComponent(nodes, edges, nodes.length);
  for (const node of nodes) parts[owner.get(node.id)!].nodes.push(node);
  for (const edge of edges) {
    const index = owner.get(edge.source);
    if (index !== undefined && owner.get(edge.target) === index)
      parts[index].edges.push(edge);
  }

  // Pack non-overlapping rows of component bounds, tallest first. Translate
  // each component as a unit so packing preserves the clearance around nodes.
  const gap = 44;
  const boxes = parts
    .map((part) => {
      const layout = layoutComponent(part.nodes, part.edges, nodes.length);
      let left = Infinity,
        right = -Infinity,
        top = Infinity,
        bottom = -Infinity;
      for (const { id } of part.nodes) {
        const { x, y } = layout.positions[id],
          r = layout.radius[id];
        left = Math.min(left, x - r);
        right = Math.max(right, x + r);
        top = Math.min(top, y - r);
        bottom = Math.max(bottom, y + r);
      }
      return {
        layout,
        left,
        top,
        width: right - left + gap,
        height: bottom - top + gap,
      };
    })
    .sort((a, b) => b.height - a.height);
  const area = boxes.reduce((sum, b) => sum + b.width * b.height, 0);
  const rowWidth = Math.max(
    Math.sqrt((area * CONTENT_WIDTH) / CONTENT_HEIGHT),
    ...boxes.map((b) => b.width)
  );
  const positions: GraphLayout["positions"] = {},
    radius: GraphLayout["radius"] = {},
    communities: GraphLayout["communities"] = {};
  let x = 0,
    y = 0,
    height = 0,
    width = 0,
    communityOffset = 0;
  for (const box of boxes) {
    if (x && x + box.width > rowWidth) {
      y += height;
      x = height = 0;
    }
    for (const [id, p] of Object.entries(box.layout.positions)) {
      positions[id] = { x: x + p.x - box.left, y: y + p.y - box.top };
      radius[id] = box.layout.radius[id];
      communities[id] = communityOffset + box.layout.communities[id];
    }
    communityOffset += 1 + Math.max(...Object.values(box.layout.communities));
    x += box.width;
    width = Math.max(width, x);
    height = Math.max(height, box.height);
  }
  for (const point of Object.values(positions)) {
    point.x += (WORLD_WIDTH - width + gap) / 2;
    point.y += (WORLD_HEIGHT - y - height + gap) / 2;
  }
  return {
    width: WORLD_WIDTH,
    height: WORLD_HEIGHT,
    positions,
    radius,
    communities,
  };
};

function layoutComponent(
  nodes: LayoutInput["nodes"],
  edges: LayoutInput["edges"],
  total: number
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
    const baseRadius = Math.max(7.5, 15 - Math.log2(total) * 0.9);
    radius[node.id] = baseRadius + Math.min(degree[node.id] || 0, 10) * 1.05;
  });

  if (count === 1) {
    positions[nodes[0].id] = { x: centerX, y: centerY };
    radius[nodes[0].id] = 18;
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
    for (const edge of edges) {
      const source = positions[edge.source];
      const target = positions[edge.target];
      if (!source || !target) continue;
      const dx = source.x - target.x;
      const dy = source.y - target.y;
      const distance = Math.max(0.01, Math.sqrt(dx * dx + dy * dy));
      const force = (distance * distance) / (ideal * 2.8);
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

/**
 * Extend an existing layout without moving nodes already on the canvas.
 *
 * Initial loads still use layoutGraph(). Expansion only places the new nodes
 * near their existing neighbours; collapse simply drops the removed nodes and
 * keeps every remaining coordinate. This is what prevents a full graph jump
 * when the user opens or closes one node.
 */
export const extendGraphLayout = (
  previous: GraphLayout | null,
  nodes: LayoutInput["nodes"],
  edges: LayoutInput["edges"]
): GraphLayout => {
  if (!previous || Object.keys(previous.positions).length === 0) {
    return layoutGraph(nodes, edges);
  }

  const nodeIds = new Set(nodes.map((node) => node.id));
  const positions: Record<string, GraphPoint> = {};
  const radius: Record<string, number> = {};
  for (const node of nodes) {
    const point = previous.positions[node.id];
    if (!point) continue;
    positions[node.id] = { ...point };
    radius[node.id] = previous.radius[node.id] || 14;
  }

  const placedIds = new Set(Object.keys(positions));
  if (placedIds.size === 0) {
    return layoutGraph(nodes, edges);
  }

  const adjacency = new Map<string, string[]>();
  for (const node of nodes) adjacency.set(node.id, []);
  for (const edge of edges) {
    if (!nodeIds.has(edge.source) || !nodeIds.has(edge.target)) continue;
    adjacency.get(edge.source)?.push(edge.target);
    adjacency.get(edge.target)?.push(edge.source);
  }

  const degree: Record<string, number> = {};
  for (const edge of edges) {
    degree[edge.source] = (degree[edge.source] || 0) + 1;
    degree[edge.target] = (degree[edge.target] || 0) + 1;
  }

  let centroidX = 0;
  let centroidY = 0;
  for (const point of Object.values(positions)) {
    centroidX += point.x;
    centroidY += point.y;
  }
  centroidX /= placedIds.size;
  centroidY /= placedIds.size;

  const existingNodes = nodes.filter((node) => placedIds.has(node.id));
  // Visit each new layer after its parents, even if a grandchild's ID sorts
  // first. Disconnected additions still have the centroid as a fallback.
  const order = [...placedIds];
  const queued = new Set(order);
  for (let i = 0; i < order.length; i++) {
    for (const id of adjacency.get(order[i]) ?? []) {
      if (queued.has(id)) continue;
      queued.add(id);
      order.push(id);
    }
  }
  const newNodes = order.slice(placedIds.size).map((id) => ({ id }));
  for (const node of nodes) if (!queued.has(node.id)) newNodes.push(node);

  const occupied = new GraphGrid();
  for (const { id } of existingNodes) {
    const point = positions[id];
    occupied.add(point.x, point.y, radius[id] + 5, radius[id] + 5);
  }
  for (const node of newNodes) {
    const placedNeighbours = (adjacency.get(node.id) || []).filter((id) =>
      placedIds.has(id)
    );
    let anchorX = centroidX;
    let anchorY = centroidY;
    if (placedNeighbours.length > 0) {
      anchorX = 0;
      anchorY = 0;
      for (const id of placedNeighbours) {
        const point = positions[id];
        anchorX += point.x;
        anchorY += point.y;
      }
      anchorX /= placedNeighbours.length;
      anchorY /= placedNeighbours.length;
    }

    const baseDistance =
      38 + Math.min(46, 14 + Math.sqrt(Math.max(1, existingNodes.length)) * 8);
    const baseRadius = Math.max(
      7.5,
      15 - Math.log2(Math.max(2, nodes.length)) * 0.9
    );
    radius[node.id] = baseRadius + Math.min(degree[node.id] || 0, 10) * 1.05;
    positions[node.id] = placeNear(
      occupied,
      { x: anchorX, y: anchorY },
      radius[node.id],
      node.id,
      baseDistance
    );
    placedIds.add(node.id);
  }

  return {
    width: previous.width || WORLD_WIDTH,
    height: previous.height || WORLD_HEIGHT,
    positions,
    radius,
    communities: detectCommunities(nodes, edges),
  };
};
