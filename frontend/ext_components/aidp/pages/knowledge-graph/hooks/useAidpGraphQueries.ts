// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import type {
  AidpGraphAddTriplesRequest,
  AidpGraphAliasMappingQuery,
  AidpGraphTriplePage,
  AidpGraphTerminologyTriple,
  AidpGraphAliasChange,
} from "@/ext_components/aidp/shared/types/graph";
import log from "@/lib/logger";

export const useAidpGraphTriples = (
  id: string,
  request: AidpGraphTriplePage,
  paused: boolean,
  enabled = true
) => {
  const scope = useAidpQueryScope();
  return useQuery({
    gcTime: 0,
    staleTime: 0,
    retry: false,
    refetchInterval: paused ? false : 30000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: !paused,
    refetchOnReconnect: !paused,
    queryKey: [...scope.key, "graph", id, "triples", request],
    queryFn: async () => {
      try {
        return await aidpKnowledgeService.queryGraphTriples(id, request);
      } catch (error) {
        log.error("Failed to load AIDP graph triples:", { id, error });
        throw error;
      }
    },
    enabled: scope.enabled && !!id && enabled,
  });
};

export const useAidpGraphAliasMappings = (
  id: string,
  request: AidpGraphAliasMappingQuery | null,
  enabled: boolean
) => {
  const scope = useAidpQueryScope();
  return useQuery({
    gcTime: 0,
    staleTime: 0,
    retry: false,
    refetchInterval: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    queryKey: [...scope.key, "graph", id, "alias-mappings", request],
    queryFn: async () => {
      if (!request) throw new Error("A search keyword is required");
      try {
        return await aidpKnowledgeService.queryGraphAliasMappings(id, request);
      } catch (error) {
        log.error("Failed to search AIDP alias mappings:", { id, error });
        throw error;
      }
    },
    enabled: scope.enabled && !!id && enabled && !!request?.keyword,
  });
};

export const useAddAidpGraphTriples = (id: string) => {
  return useMutation({
    retry: false,
    mutationFn: (payload: AidpGraphAddTriplesRequest) =>
      aidpKnowledgeService.addGraphTriples(id, payload),
  });
};

export const useDeleteAidpGraphTriples = (id: string) => {
  return useMutation({
    mutationFn: (items: AidpGraphTerminologyTriple[]) =>
      aidpKnowledgeService.deleteGraphTriples(id, items),
  });
};

export const useChangeAidpGraphAlias = (id: string) => {
  return useMutation({
    mutationFn: (payload: AidpGraphAliasChange) =>
      aidpKnowledgeService.updateGraphAliasMapping(id, payload),
  });
};
