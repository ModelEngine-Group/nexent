// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useMemo } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import type {
  AidpGraphTripleItem,
  AidpGraphTriplePage,
  AidpGraphAliasChange,
  AidpGraphTripleType,
} from "@/ext_components/aidp/shared/types/graph";
import log from "@/lib/logger";

// Keep repeated clicks and tab switches cheap while bounding the lifetime of
// cached triple pages. Explicit refresh and writes invalidate this KB immediately.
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

export const useGraphInvalidation = (id: string) => {
  const queryClient = useQueryClient();
  const queryKey = useGraphKey(id);
  return useCallback(
    (refetchType: "active" | "none" = "active") =>
      queryClient.invalidateQueries({ queryKey, refetchType }),
    [queryClient, queryKey]
  );
};

/** Load relation suggestions only when browsing ordinary triples. */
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
