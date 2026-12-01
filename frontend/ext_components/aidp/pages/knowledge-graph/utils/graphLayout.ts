// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  AidpGraphEdge,
  AidpGraphNode,
} from "@/ext_components/aidp/shared/types/graph";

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
  /** Detected communities, used only to keep related nodes together. */
  communities: Record<string, number>;
}

const WORLD_WIDTH = 2400;
const WORLD_HEIGHT = 1500;
const CONTENT_WIDTH = 820;
const CONTENT_HEIGHT = 560;
const PADDING = 80;
const MAX_ITERATIONS = 220;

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
  nodes: AidpGraphNode[],
  edges: AidpGraphEdge[]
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

  for (let iteration = 0; iteration < 16; iteration += 1) {
    let changed = false;
    const ordered = [...nodes].sort((first, second) =>
      first.id.localeCompare(second.id)
    );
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
        if (count > bestCount || (count === bestCount && label < bestLabel)) {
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

/**
 * Compute a compact, community-aware force layout in a large world space.
 *
 * The layout is intentionally denser than a plain Fruchterman-Reingold graph:
 * a weak community gravity keeps related nodes together, a strong final
 * bounding-box normalisation keeps the whole graph in the central area, and the
 * surrounding world space lets the user pan/zoom far beyond the initial view.
 */
export const layoutGraph = (
  nodes: AidpGraphNode[],
  edges: AidpGraphEdge[]
): GraphLayout => {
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
    const baseRadius = Math.max(7.5, 15 - Math.log2(count) * 0.9);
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

  for (let step = 0; step < MAX_ITERATIONS; step += 1) {
    const displacement: Record<string, GraphPoint> = {};
    for (const node of nodes) displacement[node.id] = { x: 0, y: 0 };

    // Repulsion between every pair. Degree-heavy nodes get a little more room.
    for (let firstIndex = 0; firstIndex < count; firstIndex += 1) {
      const first = nodes[firstIndex];
      const firstPosition = positions[first.id];
      for (
        let secondIndex = firstIndex + 1;
        secondIndex < count;
        secondIndex += 1
      ) {
        const second = nodes[secondIndex];
        const secondPosition = positions[second.id];
        let dx = firstPosition.x - secondPosition.x;
        let dy = firstPosition.y - secondPosition.y;
        let distance = Math.sqrt(dx * dx + dy * dy);
        if (distance < 0.01) {
          dx = 0.01 + seeded(`${first.id}:${second.id}`) * 0.02;
          dy = 0.01;
          distance = Math.sqrt(dx * dx + dy * dy);
        }
        const weight =
          0.75 +
          Math.min((degree[first.id] || 0) + (degree[second.id] || 0), 12) *
            0.045;
        const force = (ideal * ideal * 1.15 * weight) / distance;
        const fx = (dx / distance) * force;
        const fy = (dy / distance) * force;
        displacement[first.id].x += fx;
        displacement[first.id].y += fy;
        displacement[second.id].x -= fx;
        displacement[second.id].y -= fy;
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
      next.x = Math.min(WORLD_WIDTH - PADDING, Math.max(PADDING, next.x));
      next.y = Math.min(WORLD_HEIGHT - PADDING, Math.max(PADDING, next.y));
    }
    temperature *= 0.97;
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
  const scale = Math.min(
    1.6,
    Math.min(CONTENT_WIDTH / width, CONTENT_HEIGHT / height)
  );
  const sourceCenterX = (minX + maxX) / 2;
  const sourceCenterY = (minY + maxY) / 2;
  for (const node of nodes) {
    const position = positions[node.id];
    positions[node.id] = {
      x: centerX + (position.x - sourceCenterX) * scale,
      y: centerY + (position.y - sourceCenterY) * scale,
    };
  }

  // Collision relaxation: the force layout can still leave high-degree nodes
  // overlapping after the compact normalisation. Push circles apart directly so
  // "城市防汛" and similar adjacent nodes never sit on top of each other.
  const MIN_GAP = 8;
  for (let iteration = 0; iteration < 90; iteration += 1) {
    let moved = false;
    for (let firstIndex = 0; firstIndex < count; firstIndex += 1) {
      const first = nodes[firstIndex];
      const firstPosition = positions[first.id];
      const firstRadius = radius[first.id] || 12;
      for (
        let secondIndex = firstIndex + 1;
        secondIndex < count;
        secondIndex += 1
      ) {
        const second = nodes[secondIndex];
        const secondPosition = positions[second.id];
        const secondRadius = radius[second.id] || 12;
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

  return {
    width: WORLD_WIDTH,
    height: WORLD_HEIGHT,
    positions,
    radius,
    communities,
  };
};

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
  nodes: AidpGraphNode[],
  edges: AidpGraphEdge[]
): GraphLayout => {
  if (!previous || Object.keys(previous.positions).length === 0) {
    return layoutGraph(nodes, edges);
  }

  const nodeIds = new Set(nodes.map((node) => node.id));
  const positions: Record<string, GraphPoint> = {};
  const radius: Record<string, number> = {};
  const communities: Record<string, number> = {};
  for (const node of nodes) {
    const point = previous.positions[node.id];
    if (!point) continue;
    positions[node.id] = { ...point };
    radius[node.id] = previous.radius[node.id] || 14;
    communities[node.id] = previous.communities[node.id] ?? 0;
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
  const newNodes = nodes
    .filter((node) => !placedIds.has(node.id))
    .sort((first, second) => first.id.localeCompare(second.id));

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
    let bestX = anchorX + baseDistance;
    let bestY = anchorY;
    let bestClearance = -1;
    // Try a ring of candidate positions and keep the one farthest from
    // everything already placed. This keeps old nodes fixed while avoiding
    // obvious overlaps for the newly expanded neighbours.
    for (let step = 0; step < 18; step += 1) {
      const angle =
        seeded(node.id) * Math.PI * 2 +
        (step / 18) * Math.PI * 2 +
        seeded(`${node.id}:angle`) * 0.35;
      const distance =
        baseDistance +
        seeded(`${node.id}:${step}`) * Math.min(34, baseDistance * 0.5);
      const candidateX = anchorX + Math.cos(angle) * distance;
      const candidateY = anchorY + Math.sin(angle) * distance;
      let clearance = Number.POSITIVE_INFINITY;
      for (const point of Object.values(positions)) {
        const dx = candidateX - point.x;
        const dy = candidateY - point.y;
        clearance = Math.min(clearance, Math.sqrt(dx * dx + dy * dy));
      }
      if (clearance > bestClearance) {
        bestClearance = clearance;
        bestX = candidateX;
        bestY = candidateY;
      }
    }

    positions[node.id] = { x: bestX, y: bestY };
    const baseRadius = Math.max(
      7.5,
      15 - Math.log2(Math.max(2, nodes.length)) * 0.9
    );
    radius[node.id] = baseRadius + Math.min(degree[node.id] || 0, 10) * 1.05;
    const neighbourCommunity = placedNeighbours
      .map((id) => communities[id])
      .find((value) => value !== undefined);
    communities[node.id] = neighbourCommunity ?? 0;
    placedIds.add(node.id);
  }

  return {
    width: previous.width || WORLD_WIDTH,
    height: previous.height || WORLD_HEIGHT,
    positions,
    radius,
    communities,
  };
};
