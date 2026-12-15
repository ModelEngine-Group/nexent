// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useMemo } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import type {
  AidpGraphEdge,
  AidpGraphNode,
  AidpGraphTripleItem,
  AidpGraphTriplePage,
  AidpGraphAliasChange,
  AidpGraphTripleType,
} from "@/ext_components/aidp/shared/types/graph";
import log from "@/lib/logger";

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
  topk = 20
) => {
  const scope = useAidpQueryScope();
  return useQuery({
    ...graphReadOptions,
    queryKey: [...scope.key, "graph", id, "statistics", topk],
    queryFn: () => aidpKnowledgeService.getGraphStatistics(id, 3, topk),
    enabled: scope.enabled && enabled && !!id,
  });
};

/** Load only missing details for the visible panel. Repeated click events
 * (including those preceding a double-click) share the same query. */
export const useGraphNodeDetail = (id: string, node: AidpGraphNode | null) => {
  const scope = useAidpQueryScope();
  const nodeId = node?.id;
  return useQuery({
    ...graphReadOptions,
    queryKey: [...scope.key, "graph", id, "node", nodeId],
    enabled: scope.enabled && !!nodeId,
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
      return result.edges.find((item) => item.id === edge.id) ?? null;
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
