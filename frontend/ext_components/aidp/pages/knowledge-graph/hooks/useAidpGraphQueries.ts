// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useMemo } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import type {
  AidpGraphEdge,
  AidpGraphTripleItem,
  AidpGraphTriplePage,
  AidpGraphAliasChange,
  AidpGraphTripleType,
} from "@/ext_components/aidp/shared/types/graph";
import log from "@/lib/logger";
import { chunkText, isChunk, nodeSource } from "../utils/graphNodeDetail";

// Keep repeated clicks and tab switches cheap while bounding the lifetime of
// cached subgraphs. Explicit refresh and writes invalidate this KB immediately.
const graphReadOptions = {
  staleTime: 30_000,
  gcTime: 60_000,
  refetchOnWindowFocus: false,
  retry: false,
};

const useGraphKey = (id: string) => {
  const { key } = useAidpQueryScope();
  return useMemo(() => [...key, "graph", id], [key, id]);
};

export const useGraphRead = (id: string) => {
  const queryClient = useQueryClient();
  const key = useGraphKey(id);
  return useCallback(
    <T>(params: unknown[], queryFn: () => Promise<T>) =>
      queryClient.fetchQuery({
        ...graphReadOptions,
        queryKey: [...key, ...params],
        queryFn,
      }),
    [key, queryClient]
  );
};

export const useGraphInvalidation = (id: string) => {
  const queryClient = useQueryClient();
  const queryKey = useGraphKey(id);
  return useCallback(
    (refetchType: "active" | "none" = "active") =>
      queryClient.invalidateQueries({ queryKey, refetchType }),
    [queryClient, queryKey]
  );
};

/**
 * Whole-graph statistics. Called only when the graph tab is visible and the
 * knowledge base has the graph enabled, because a disabled KB has no graph.
 */
export const useAidpGraphStatistics = (
  id: string,
  enabled: boolean,
  edgeTopk?: number
) => {
  const scope = useAidpQueryScope();
  return useQuery({
    ...graphReadOptions,
    queryKey: [...scope.key, "graph", id, "statistics", edgeTopk],
    queryFn: () => aidpKnowledgeService.getGraphStatistics(id, edgeTopk),
    enabled: scope.enabled && enabled && !!id,
  });
};

/** Load only missing details for the visible panel. Repeated click events
 * (including those preceding a double-click) share the same query. */
export const useGraphNodeDetail = (
  id: string,
  nodeId: string | undefined,
  fetchMissing: boolean
) => {
  const scope = useAidpQueryScope();
  return useQuery({
    ...graphReadOptions,
    queryKey: [...scope.key, "graph", id, "node", nodeId],
    enabled: scope.enabled && !!nodeId && fetchMissing,
    queryFn: async () => {
      if (!nodeId) return null;
      const result = await aidpKnowledgeService.getGraphNodes(id, {
        node_ids: [nodeId],
        limit_count: 1,
      });
      return result.nodes.find((item) => item.id === nodeId) ?? null;
    },
  });
};

export const useGraphEdgeDetail = (id: string, edge: AidpGraphEdge | null) => {
  const scope = useAidpQueryScope();
  const client = useQueryClient();
  return useQuery({
    ...graphReadOptions,
    queryKey: [...scope.key, "graph", id, "edge", edge?.id],
    enabled:
      scope.enabled && !!edge?.source && !!edge.target && !!edge.relation,
    queryFn: async () => {
      if (!edge) return null;
      const result = await aidpKnowledgeService.queryGraphEdges(id, 1, {
        headNodeId: edge.source,
        tailNodeId: edge.target,
        relationFilter: { relation: edge.relation },
      });
      const match = result.edges.find(
        (item) =>
          item.id === edge.id &&
          item.source === edge.source &&
          item.target === edge.target &&
          item.relation === edge.relation
      );
      if (!match) return null;
      const nodes = result.nodes.filter(
        (node) => node.id === match.source || node.id === match.target
      );
      // Keep endpoint attributes returned by Edges for subsequent node clicks.
      for (const node of nodes) {
        const key = [...scope.key, "graph", id, "node", node.id];
        if (Object.keys(node.properties).length && !client.getQueryData(key))
          client.setQueryData(key, node);
      }
      return { edge: match, nodes };
    },
  });
};

// Mounted only for an explicitly opened source row. Opaque IDs cannot
// be sent to the numeric document chunk endpoint.
export const useGraphSource = (
  id: string,
  chunkId: string,
  enabled: boolean
) => {
  const scope = useAidpQueryScope();
  return useQuery({
    ...graphReadOptions,
    queryKey: [...scope.key, "graph", id, "source", chunkId],
    enabled: enabled && scope.enabled && !!id && !!chunkId,
    queryFn: async ({ signal }) => {
      if (
        /^(0|[1-9]\d*)$/.test(chunkId) &&
        Number.isSafeInteger(Number(chunkId))
      ) {
        const chunk = await aidpKnowledgeService.getChunk(id, chunkId, signal);
        if (String(chunk.chunk_id) !== chunkId) return null;
        return { name: chunk.file_name, text: chunk.chunk_text };
      }
      const result = await aidpKnowledgeService.getGraphSubgraph(id, {
        seed_node_ids: [],
        chunk_id: chunkId,
        hop: 1,
        edge_limit_begin: 0,
        edge_limit_count: 100,
      });
      const matches = result.nodes.filter(
        (n) => isChunk(n) && nodeSource(n).chunk === chunkId
      );
      if (matches.length !== 1) return null;
      const node = matches[0];
      return { name: nodeSource(node).name, text: chunkText(node) };
    },
  });
};

export const useAidpGraphTriples = (
  id: string,
  enabled: boolean,
  request: AidpGraphTriplePage
) => {
  const scope = useAidpQueryScope();
  return useQuery({
    ...graphReadOptions,
    queryKey: [...scope.key, "graph", id, "triples", request],
    queryFn: async () => {
      try {
        return await aidpKnowledgeService.queryGraphTriples(id, request);
      } catch (error) {
        log.error("Failed to load AIDP graph triples:", { id, error });
        throw error;
      }
    },
    enabled: scope.enabled && enabled && !!id,
  });
};

// The management page invalidates once per user action, including partial
// successes, instead of fetching the list after each item of a batch.
export const useAddAidpGraphTriples = (id: string) => {
  return useMutation({
    mutationFn: (payload: {
      type: AidpGraphTripleType;
      items: AidpGraphTripleItem[];
    }) => aidpKnowledgeService.addGraphTriples(id, payload.type, payload.items),
  });
};

export const useDeleteAidpGraphTriples = (id: string) => {
  return useMutation({
    mutationFn: (
      items: {
        source: { term: string };
        relation: string;
        target: { term: string };
      }[]
    ) => aidpKnowledgeService.deleteGraphTriples(id, items),
  });
};

export const useChangeAidpGraphAlias = (id: string) => {
  return useMutation({
    mutationFn: (payload: AidpGraphAliasChange) =>
      aidpKnowledgeService.updateGraphAliasMapping(id, payload),
  });
};
