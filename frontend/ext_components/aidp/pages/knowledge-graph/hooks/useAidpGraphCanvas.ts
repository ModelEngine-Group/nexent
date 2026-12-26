// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import type {
  AidpGraphEdge,
  AidpGraphNode,
  AidpGraphSubgraph,
} from "@/ext_components/aidp/shared/types/graph";
import {
  GRAPH_MAX_EXPANSION_SEEDS,
  GRAPH_MAX_NODES,
  GRAPH_NODE_LIMIT,
  computeNodeLevels,
  maxNodeLevel,
  nodeDegrees,
  pickPreviewMainNode,
} from "../utils/graphLevels";
import {
  extendGraphLayout,
  type GraphLayout,
  type LayoutInput,
} from "../utils/graphLayout";
import { isChunk, nodeSource } from "../utils/graphNodeDetail";
import { useGraphRead } from "./useAidpGraphQueries";

export type AidpGraphTruncation =
  | { kind: "nodeCap"; limit: number; dropped: number }
  | { kind: "seedCap"; limit: number; dropped: number };

interface CanvasMaps {
  nodes: Record<string, AidpGraphNode>;
  edges: Record<string, AidpGraphEdge>;
}

const SUBGRAPH_EDGE_LIMIT = 160;
const EMPTY_MAPS: CanvasMaps = { nodes: {}, edges: {} };

const edgesToMap = (edges: AidpGraphEdge[]): Record<string, AidpGraphEdge> =>
  Object.fromEntries(edges.map((edge) => [edge.id, edge]));

interface MergeResult {
  next: CanvasMaps;
  droppedNodes: number;
}

/**
 * Merge one sub-graph response into the canvas while keeping the node cap.
 *
 * Existing nodes are always retained. Required nodes (search result mains) are
 * added first so an anchor is never dropped in favour of an incidental
 * neighbour. Every edge whose endpoint was dropped is dropped as well.
 */
const mergeSubgraph = (
  current: CanvasMaps,
  subgraph: AidpGraphSubgraph,
  requiredNodes: AidpGraphNode[] = [],
  maxNodes: number = GRAPH_MAX_NODES
): MergeResult => {
  const nextNodes = { ...current.nodes };
  const nextEdges = { ...current.edges };
  let nodeCount = Object.keys(nextNodes).length;
  let droppedNodes = 0;

  const addNode = (node: AidpGraphNode) => {
    if (nextNodes[node.id]) {
      const previous = nextNodes[node.id];
      nextNodes[node.id] = {
        ...node,
        name: node.name === node.id ? previous.name : node.name,
        type: node.type === "unknown" ? previous.type : node.type,
        properties: { ...previous.properties, ...node.properties },
      };
      return;
    }
    if (nodeCount >= maxNodes) {
      droppedNodes += 1;
      return;
    }
    nextNodes[node.id] = node;
    nodeCount += 1;
  };

  for (const node of requiredNodes) addNode(node);
  for (const node of subgraph.nodes || []) addNode(node);

  for (const edge of subgraph.edges || []) {
    if (!nextNodes[edge.source] || !nextNodes[edge.target]) continue;
    nextEdges[edge.id] = edge;
  }

  return {
    next: { nodes: nextNodes, edges: nextEdges },
    droppedNodes,
  };
};

/**
 * Canvas state for one knowledge base graph.
 *
 * Main nodes are level 0 anchors (initial preview: highest-degree node; search:
 * the selected result nodes). Collapse removes the
 * selected node's edges to the next level and hides nodes that become isolated,
 * unless they are main nodes. Existing coordinates are preserved by
 * ``extendGraphLayout`` so expand/collapse never re-layouts the whole canvas.
 */
export const useAidpGraphCanvas = (
  knowledgeBaseId: string,
  enabled: boolean,
  expansionHop: number,
  initialChunkId?: string | null
) => {
  const [nodeMap, setNodeMap] = useState<Record<string, AidpGraphNode>>({});
  const [edgeMap, setEdgeMap] = useState<Record<string, AidpGraphEdge>>({});
  const [layout, setLayout] = useState<GraphLayout>(() =>
    extendGraphLayout(null, [], [])
  );
  const [mainNodeIds, setMainNodeIds] = useState<string[]>([]);
  const [maxNodes, setNodeLimit] = useState(GRAPH_MAX_NODES);
  // The display limit applies to the next merge, not the upstream query.
  const limitRef = useRef(GRAPH_MAX_NODES);
  const setMaxNodes = useCallback((limit: number) => {
    limitRef.current = Math.min(
      GRAPH_NODE_LIMIT,
      Math.max(100, Math.trunc(limit))
    );
    setNodeLimit(limitRef.current);
  }, []);
  const requestIdRef = useRef(0);
  const readGraph = useGraphRead(knowledgeBaseId);
  type Cursor = {
    seeds: string[];
    hop: number;
    chunkId?: string | null;
    offset: number;
    total: number;
  };
  const [cursor, setCursor] = useState<Cursor | null>(null);
  const getSubgraph = useCallback(
    async (
      seeds: string[],
      hop: number,
      chunkId?: string | null,
      offset = 0,
      size = chunkId ? 1000 : SUBGRAPH_EDGE_LIMIT
    ) => {
      const ticket = requestIdRef.current;
      const payload = {
        seed_node_ids: seeds,
        ...(chunkId ? { chunk_id: chunkId } : {}),
        hop,
        edge_limit_begin: offset,
        edge_limit_count: size,
      };
      const result = await readGraph(["subgraph", payload], () =>
        aidpKnowledgeService.getGraphSubgraph(knowledgeBaseId, payload)
      );
      const next = offset + result.edges.length,
        total = result.total_edge_count ?? next;
      if (ticket === requestIdRef.current)
        setCursor(
          (seeds.length || chunkId) &&
            next > offset &&
            next < total &&
            next <= 100000
            ? { seeds, hop, chunkId, offset: next, total }
            : null
        );
      return result;
    },
    [knowledgeBaseId, readGraph]
  );
  const [truncation, setTruncation] = useState<AidpGraphTruncation | null>(
    null
  );
  const [loading, setLoading] = useState(false);
  const [expandingKey, setExpandingKey] = useState<string | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [loaded, setLoaded] = useState(false);

  const nodeRef = useRef(nodeMap);
  const edgeRef = useRef(edgeMap);
  const layoutRef = useRef(layout);
  const mainRef = useRef(mainNodeIds);

  const workerRef = useRef<Worker | null>(null);
  const [layoutPending, setLayoutPending] = useState(false);
  useEffect(
    () => () => {
      workerRef.current?.terminate();
      workerRef.current = null;
    },
    []
  );

  const applyMaps = useCallback(
    (maps: CanvasMaps, preserveLayout = false, preferredIds?: string[]) => {
      workerRef.current?.terminate();
      workerRef.current = null;
      nodeRef.current = maps.nodes;
      edgeRef.current = maps.edges;
      const nodes = Object.values(maps.nodes);
      const edges = Object.values(maps.edges);
      const commit = (next: GraphLayout) => {
        layoutRef.current = next;
        setNodeMap(maps.nodes);
        setEdgeMap(maps.edges);
        setLayout(next);
        setLayoutPending(false);
      };
      const previous = layoutRef.current;
      // Keep the last coordinates on collapse, including hidden neighbours.
      if (
        preserveLayout &&
        nodes.every((node) => previous.positions[node.id])
      ) {
        commit(previous);
        return;
      }
      const fallback = () =>
        commit(extendGraphLayout(previous, nodes, edges, preferredIds));
      if (nodes.length < 100 || typeof Worker === "undefined") {
        fallback();
        return;
      }
      try {
        const worker = new Worker(
          new URL("../utils/graphLayout.worker.ts", import.meta.url),
          { type: "module" }
        );
        workerRef.current = worker;
        setLayoutPending(true);
        const finish = (next?: GraphLayout) => {
          if (workerRef.current !== worker) return;
          worker.terminate();
          workerRef.current = null;
          if (next) commit(next);
          else fallback();
        };
        worker.onmessage = ({ data }: MessageEvent<GraphLayout>) =>
          finish(data);
        worker.onerror = () => finish();
        worker.addEventListener("messageerror", () => finish(), { once: true });
        worker.postMessage({
          previous,
          nodes: nodes.map(({ id }) => ({ id })),
          edges: edges.map(({ source, target, relation }) => ({
            source,
            target,
            relation,
          })),
          preferredIds,
        } satisfies LayoutInput);
      } catch {
        workerRef.current?.terminate();
        workerRef.current = null;
        fallback();
      }
    },
    []
  );

  const applyMainNodeIds = useCallback((ids: string[]) => {
    const unique = Array.from(new Set(ids.filter((id) => Boolean(id))));
    mainRef.current = unique;
    setMainNodeIds(unique);
  }, []);

  const resetCanvas = useCallback(() => {
    layoutRef.current = extendGraphLayout(null, [], []);
    applyMaps(EMPTY_MAPS);
    applyMainNodeIds([]);
    setTruncation(null);
    setLoaded(false);
  }, [applyMainNodeIds, applyMaps]);

  const mergeResult = useCallback(
    (result: MergeResult, preferredIds?: string[]) => {
      applyMaps(result.next, false, preferredIds);
      if (result.droppedNodes > 0) {
        setTruncation({
          kind: "nodeCap",
          limit: limitRef.current,
          dropped: result.droppedNodes,
        });
      }
    },
    [applyMaps]
  );

  const loadInitial = useCallback(async () => {
    const requestId = ++requestIdRef.current;
    setExpandingKey(null);
    setLoading(true);
    setError(null);
    try {
      const preview = await getSubgraph([], 1, initialChunkId);
      if (requestId !== requestIdRef.current) return;

      const previewNodes = preview.nodes || [];
      const target = initialChunkId
        ? previewNodes.find(
            (node) => isChunk(node) && nodeSource(node).chunk === initialChunkId
          )
        : undefined;
      layoutRef.current = extendGraphLayout(null, [], []);
      applyMaps(EMPTY_MAPS);
      const result = mergeSubgraph(
        EMPTY_MAPS,
        initialChunkId && !target ? { nodes: [], edges: [] } : preview,
        target ? [target] : [],
        limitRef.current
      );
      const previewMain =
        target?.id ??
        pickPreviewMainNode(
          Object.values(result.next.nodes),
          Object.values(result.next.edges)
        );
      mergeResult(result, target ? [target.id] : undefined);
      applyMainNodeIds(previewMain ? [previewMain] : []);
      setLoaded(true);
    } catch (caught) {
      if (requestId !== requestIdRef.current) return;
      setError(
        caught instanceof Error
          ? caught
          : new Error("Failed to load the knowledge graph")
      );
    } finally {
      if (requestId === requestIdRef.current) setLoading(false);
    }
  }, [applyMainNodeIds, applyMaps, initialChunkId, getSubgraph, mergeResult]);

  useEffect(() => {
    if (!enabled || !knowledgeBaseId) return;
    // Deferred so the first request does not synchronously set loading state
    // during the effect itself (React's set-state-in-effect rule).
    const timer = window.setTimeout(() => {
      void loadInitial();
    }, 0);
    return () => {
      window.clearTimeout(timer);
      requestIdRef.current += 1;
    };
  }, [enabled, knowledgeBaseId, loadInitial]);

  const reload = useCallback(() => {
    resetCanvas();
    void loadInitial();
  }, [loadInitial, resetCanvas]);

  /** Replace the whole canvas with a subgraph rooted at search result mains. */
  const replaceWithMains = useCallback(
    async (mainNodes: AidpGraphNode[], hop: number) => {
      const seeds = Array.from(
        new Set(mainNodes.map((node) => node.id).filter(Boolean))
      );
      if (seeds.length === 0) return;
      const requestId = ++requestIdRef.current;
      setExpandingKey(null);
      setLoading(true);
      setError(null);
      try {
        const subgraph = await getSubgraph(seeds, hop);
        if (requestId !== requestIdRef.current) return;
        layoutRef.current = extendGraphLayout(null, [], []);
        applyMaps(EMPTY_MAPS);
        const result = mergeSubgraph(
          EMPTY_MAPS,
          subgraph,
          mainNodes,
          limitRef.current
        );
        mergeResult(result, seeds);
        applyMainNodeIds(seeds);
        setLoaded(true);
        return true;
      } catch (caught) {
        if (requestId !== requestIdRef.current) return;
        setError(
          caught instanceof Error
            ? caught
            : new Error("Failed to load the search subgraph")
        );
      } finally {
        if (requestId === requestIdRef.current) setLoading(false);
      }
    },
    [applyMainNodeIds, applyMaps, getSubgraph, mergeResult]
  );

  /** Merge a search-result subgraph into the canvas and promote its roots. */
  const mergeWithMains = useCallback(
    async (mainNodes: AidpGraphNode[], hop: number) => {
      const seeds = Array.from(
        new Set(mainNodes.map((node) => node.id).filter(Boolean))
      );
      if (seeds.length === 0) return;
      const requestId = ++requestIdRef.current;
      setExpandingKey(null);
      setLoading(true);
      setError(null);
      try {
        const subgraph = await getSubgraph(seeds, hop);
        if (requestId !== requestIdRef.current) return;
        const result = mergeSubgraph(
          { nodes: nodeRef.current, edges: edgeRef.current },
          subgraph,
          mainNodes,
          limitRef.current
        );
        mergeResult(result);
        applyMainNodeIds([...mainRef.current, ...seeds]);
        setLoaded(true);
        return true;
      } catch (caught) {
        if (requestId !== requestIdRef.current) return;
        setError(
          caught instanceof Error
            ? caught
            : new Error("Failed to merge the search subgraph")
        );
      } finally {
        if (requestId === requestIdRef.current) setLoading(false);
      }
    },
    [applyMainNodeIds, getSubgraph, mergeResult]
  );

  // Read a bounded batch on explicit demand. Commit once, including only endpoints
  // that fit, and resume on the first unconsumed edge after raising the limit.
  const loadMore = useCallback(async () => {
    if (!cursor || loading || layoutPending || expandingKey) return;
    const ticket = ++requestIdRef.current;
    let maps = { nodes: nodeRef.current, edges: edgeRef.current };
    let offset = cursor.offset;
    setLoading(true);
    setError(null);
    try {
      for (
        let page = 0;
        page < 10 && offset < cursor.total && offset <= 100000;
        page++
      ) {
        const room = limitRef.current - Object.keys(maps.nodes).length;
        if (room <= 0) break;
        const result = await getSubgraph(
          cursor.seeds,
          cursor.hop,
          cursor.chunkId,
          offset,
          Math.min(room, 1000)
        );
        if (ticket !== requestIdRef.current) return;
        if (!result.edges.length) {
          offset = cursor.total;
          break;
        }
        const merged = mergeSubgraph(maps, result, [], limitRef.current);
        maps = merged.next;
        const missed = result.edges.findIndex((e) => !maps.edges[e.id]);
        offset += missed < 0 ? result.edges.length : missed;
        if (missed >= 0) break;
      }
      if (ticket !== requestIdRef.current) return;
      setCursor(
        offset < cursor.total && offset <= 100000 ? { ...cursor, offset } : null
      );
      mergeResult({ next: maps, droppedNodes: 0 }, mainRef.current);
    } catch (err) {
      if (ticket !== requestIdRef.current) return;
      setCursor(cursor);
      setError(err instanceof Error ? err : new Error("Subgraph page failed"));
    } finally {
      if (ticket === requestIdRef.current) setLoading(false);
    }
  }, [cursor, loading, layoutPending, expandingKey, getSubgraph, mergeResult]);

  /** Always query around the selected node, including after collapse. */
  const expandNextLevel = useCallback(
    async (nodeId: string) => {
      if (!nodeId) return;
      if (
        cursor?.hop === expansionHop &&
        cursor.seeds.length === 1 &&
        cursor.seeds[0] === nodeId
      )
        return loadMore();
      const requestId = ++requestIdRef.current;
      const key = `node:${nodeId}`;
      setLoading(false);
      setExpandingKey(key);
      setError(null);
      try {
        const subgraph = await getSubgraph([nodeId], expansionHop);
        if (requestId !== requestIdRef.current) return;
        const result = mergeSubgraph(
          { nodes: nodeRef.current, edges: edgeRef.current },
          subgraph,
          [],
          limitRef.current
        );
        mergeResult(result);
      } catch (caught) {
        if (requestId !== requestIdRef.current) return;
        setError(
          caught instanceof Error
            ? caught
            : new Error("Failed to expand the knowledge graph")
        );
      } finally {
        if (requestId === requestIdRef.current) setExpandingKey(null);
      }
    },
    [cursor, loadMore, expansionHop, getSubgraph, mergeResult]
  );

  /**
   * Collapse the selected node's next layer.
   *
   * Only edges from this node to nodes exactly one level deeper are removed;
   * a child survives while another visible edge still connects it. A non-main
   * node with no visible edge is hidden. Main nodes are never removed.
   */
  const collapseNextLevel = useCallback(
    (nodeId: string) => {
      const nodes = Object.values(nodeRef.current);
      const edges = Object.values(edgeRef.current);
      const levels = computeNodeLevels(nodes, edges, mainRef.current);
      const nodeLevel = levels[nodeId];
      if (nodeLevel === undefined) return;

      const nextEdges = edges.filter((edge) => {
        if (edge.source !== nodeId && edge.target !== nodeId) return true;
        const otherId = edge.source === nodeId ? edge.target : edge.source;
        return levels[otherId] !== nodeLevel + 1;
      });

      const degree = nodeDegrees(nextEdges);
      const mainIds = new Set(mainRef.current);
      const nextNodes = { ...nodeRef.current };
      for (const node of nodes) {
        if (node.id === nodeId || mainIds.has(node.id)) continue;
        if ((degree[node.id] || 0) === 0) delete nextNodes[node.id];
      }

      setCursor(null);
      applyMaps({ nodes: nextNodes, edges: edgesToMap(nextEdges) }, true);
      setError(null);
    },
    [applyMaps]
  );

  /** Expand around the deepest visible layer. */
  const expandNextLayer = useCallback(async () => {
    const nodes = Object.values(nodeRef.current);
    if (nodes.length === 0) return;
    const edges = Object.values(edgeRef.current);
    const levels = computeNodeLevels(nodes, edges, mainRef.current);
    const deepest = maxNodeLevel(levels);
    const degree = nodeDegrees(edges);
    const frontier = nodes
      .filter((node) => levels[node.id] === deepest)
      .sort((first, second) => {
        const difference = (degree[second.id] || 0) - (degree[first.id] || 0);
        return difference !== 0
          ? difference
          : first.id.localeCompare(second.id);
      });
    if (frontier.length === 0) return;
    const seeds = frontier
      .slice(0, GRAPH_MAX_EXPANSION_SEEDS)
      .map((node) => node.id);
    if (frontier.length > GRAPH_MAX_EXPANSION_SEEDS) {
      setTruncation({
        kind: "seedCap",
        limit: GRAPH_MAX_EXPANSION_SEEDS,
        dropped: frontier.length - GRAPH_MAX_EXPANSION_SEEDS,
      });
    }

    const requestId = ++requestIdRef.current;
    setLoading(false);
    setExpandingKey("layer");
    setError(null);
    try {
      const subgraph = await getSubgraph(seeds, expansionHop);
      if (requestId !== requestIdRef.current) return;
      const result = mergeSubgraph(
        { nodes: nodeRef.current, edges: edgeRef.current },
        subgraph,
        [],
        limitRef.current
      );
      mergeResult(result);
    } catch (caught) {
      if (requestId !== requestIdRef.current) return;
      setError(
        caught instanceof Error
          ? caught
          : new Error("Failed to expand the next layer")
      );
    } finally {
      if (requestId === requestIdRef.current) setExpandingKey(null);
    }
  }, [expansionHop, getSubgraph, mergeResult]);

  /** Hide the deepest visible layer (non-main nodes and their incident edges). */
  const collapseOutermostLayer = useCallback(() => {
    const nodes = Object.values(nodeRef.current);
    const edges = Object.values(edgeRef.current);
    const levels = computeNodeLevels(nodes, edges, mainRef.current);
    const deepest = maxNodeLevel(levels);
    if (deepest <= 0) return;

    const mainIds = new Set(mainRef.current);
    const removeIds = new Set(
      nodes
        .filter((node) => levels[node.id] === deepest && !mainIds.has(node.id))
        .map((node) => node.id)
    );
    if (removeIds.size === 0) return;

    const nextNodes = { ...nodeRef.current };
    for (const id of removeIds) delete nextNodes[id];
    const nextEdges = edges.filter(
      (edge) => !removeIds.has(edge.source) && !removeIds.has(edge.target)
    );

    const degree = nodeDegrees(nextEdges);
    for (const node of Object.values(nextNodes)) {
      if (mainIds.has(node.id)) continue;
      if ((degree[node.id] || 0) === 0) delete nextNodes[node.id];
    }

    applyMaps({ nodes: nextNodes, edges: edgesToMap(nextEdges) }, true);
    setError(null);
  }, [applyMaps]);

  const nodes = useMemo(() => Object.values(nodeMap), [nodeMap]);
  const edges = useMemo(() => Object.values(edgeMap), [edgeMap]);

  return {
    nodes,
    edges,
    layout,
    mainNodeIds,
    maxNodes,
    setMaxNodes,
    loadMore,
    remaining:
      cursor && cursor.hop === expansionHop ? cursor.total - cursor.offset : 0,
    truncation,
    loading: loading || layoutPending,
    loaded: loaded && (!layoutPending || nodes.length > 0),
    expandingKey,
    error,
    reload,
    replaceWithMains,
    mergeWithMains,
    expandNextLevel,
    collapseNextLevel,
    expandNextLayer,
    collapseOutermostLayer,
  };
};
