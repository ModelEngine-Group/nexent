// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import type {
  AidpGraphTripleItem,
  AidpGraphTripleType,
} from "@/ext_components/aidp/shared/types/graph";
import log from "@/lib/logger";

/**
 * Whole-graph statistics. Called only when the graph tab is visible and the
 * knowledge base has the graph enabled, because a disabled KB has no graph.
 */
export const useAidpGraphStatistics = (id: string, enabled: boolean) => {
  const scope = useAidpQueryScope();
  return useQuery({
    queryKey: [...scope.key, "graph", "statistics", id],
    queryFn: () => aidpKnowledgeService.getGraphStatistics(id),
    enabled: scope.enabled && enabled && !!id,
    refetchOnWindowFocus: false,
    retry: false,
  });
};

/**
 * Bounded edge slice for diagnostics or future canvas views.
 *
 * AIDP exposes no paging or total count for this read, so `edgeLimit` is the
 * only control and any caller must state that the list is capped.
 */
export const useAidpGraphEdges = (
  id: string,
  edgeLimit: number,
  enabled: boolean
) => {
  const scope = useAidpQueryScope();
  return useQuery({
    queryKey: [...scope.key, "graph", "edges", id, edgeLimit],
    queryFn: async () => {
      try {
        return await aidpKnowledgeService.queryGraphEdges(id, edgeLimit);
      } catch (error) {
        log.error("Failed to load AIDP graph edges:", { id, edgeLimit, error });
        throw error;
      }
    },
    enabled: scope.enabled && enabled && !!id,
    refetchOnWindowFocus: false,
    retry: false,
  });
};

/**
 * Three triple record groups. The upstream query is a temporary adapter; the
 * UI must not treat this as a paged full-triple list.
 */
export const useAidpGraphTriples = (id: string, enabled: boolean) => {
  const scope = useAidpQueryScope();
  return useQuery({
    queryKey: [...scope.key, "graph", "triples", id],
    queryFn: async () => {
      try {
        return await aidpKnowledgeService.queryGraphTriples(id);
      } catch (error) {
        log.error("Failed to load AIDP graph triples:", { id, error });
        throw error;
      }
    },
    enabled: scope.enabled && enabled && !!id,
    refetchOnWindowFocus: false,
    retry: false,
  });
};

/** Invalidate every graph read after a successful write. */
const useGraphInvalidation = () => {
  const scope = useAidpQueryScope();
  const queryClient = useQueryClient();
  return () =>
    queryClient.invalidateQueries({ queryKey: [...scope.key, "graph"] });
};

export const useAddAidpGraphTriples = (id: string) => {
  const invalidate = useGraphInvalidation();
  return useMutation({
    mutationFn: (payload: {
      type: AidpGraphTripleType;
      items: AidpGraphTripleItem[];
    }) => aidpKnowledgeService.addGraphTriples(id, payload.type, payload.items),
    onSuccess: () => invalidate(),
  });
};

export const useDeleteAidpGraphTriples = (id: string) => {
  const invalidate = useGraphInvalidation();
  return useMutation({
    mutationFn: (
      items: {
        source: { term: string };
        relation: string;
        target: { term: string };
      }[]
    ) => aidpKnowledgeService.deleteGraphTriples(id, items),
    onSuccess: () => invalidate(),
  });
};

export const useRejectAidpGraphAlias = (id: string) => {
  const invalidate = useGraphInvalidation();
  return useMutation({
    mutationFn: (payload: { entity: string; standard: string }) =>
      aidpKnowledgeService.updateGraphAliasMapping(id, {
        action: "reject",
        ...payload,
      }),
    onSuccess: () => invalidate(),
  });
};

export const useConfirmAidpGraphAlias = (id: string) => {
  const invalidate = useGraphInvalidation();
  return useMutation({
    mutationFn: (payload: { entity: string; standard: string }) =>
      aidpKnowledgeService.updateGraphAliasMapping(id, {
        action: "confirm",
        ...payload,
      }),
    onSuccess: () => invalidate(),
  });
};
