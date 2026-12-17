// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useState, useCallback } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import knowledgeBaseService, { savedKnowledgeOptions, type SavedKnowledgeBinding } from "@/services/knowledgeBaseService";
import { KnowledgeBase } from "@/types/knowledgeBase";
import log from "@/lib/logger";
import { showErrorToUser } from "@/const/errorMessageI18n";

/**
 * Query key factory for knowledge bases
 */
export const knowledgeBaseKeys = {
  all: ["knowledgeBases"] as const,
  lists: () => [...knowledgeBaseKeys.all, "list"] as const,
  list: (toolType: string, connectionScope?: string) =>
    connectionScope
      ? ([...knowledgeBaseKeys.lists(), toolType, connectionScope] as const)
      : ([...knowledgeBaseKeys.lists(), toolType] as const),
};

const fingerprintCredential = (credential?: string): string => {
  const value = credential || "";
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return `${value.length}:${(hash >>> 0).toString(16)}`;
};

const getKnowledgeBaseConnectionScope = (
  toolType: string | null,
  config?: {
    serverUrl?: string;
    apiKey?: string;
    userId?: string;
    knowledgeSpaceId?: string;
    tenantId?: string;
    saved?: SavedKnowledgeBinding;
  }
): string => {
  const serverUrl = config?.serverUrl?.trim() || "";
  if (toolType === "dify_search" || toolType === "ragflow_search" || toolType === "idata_search") {
    return JSON.stringify([serverUrl, config?.saved?.agentId, config?.saved?.toolId, config?.userId, config?.knowledgeSpaceId, fingerprintCredential(config?.apiKey)]);
  }
  if (toolType !== "ind_aidp_search") {
    return serverUrl;
  }
  const tenantId = config?.tenantId?.trim() || "aidp";
  return [serverUrl, tenantId, fingerprintCredential(config?.apiKey)].join("|");
};

export function useIdataSpaces(
  enabled: boolean,
  serverUrl: string,
  userId: string,
  apiKey: string,
  saved?: SavedKnowledgeBinding
) {
  const scope = getKnowledgeBaseConnectionScope("idata_search", { serverUrl, userId, apiKey, saved });
  return useQuery({
    queryKey: ["knowledgeSpaces", "idata_search", scope],
    enabled: enabled && !!serverUrl && !!userId && !!(apiKey || saved),
    queryFn: () => saved && !apiKey
      ? savedKnowledgeOptions(saved, "idata_search", "spaces", serverUrl, userId)
      : knowledgeBaseService.getIdataKnowledgeSpaces(serverUrl, apiKey, userId),
    retry: false,
  });
}

/**
 * Hook for fetching knowledge bases based on tool type with React Query caching
 * Uses cache to avoid repeated API calls on the same page
 */
export function useKnowledgeBasesForToolConfig(
  toolType:
    | "knowledge_base_search"
    | "dify_search"
    | "datamate_search"
    | "idata_search"
    | "haotian_search"
    | "ragflow_search"
    | "aidp_search"
    | "ind_aidp_search"
    | null = null,
  config?: {
    serverUrl?: string;
    apiKey?: string;
    userId?: string;
    knowledgeSpaceId?: string;
    tenantId?: string;
    saved?: SavedKnowledgeBinding;
  }
) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();

  // Support both difyConfig and datamateConfig naming conventions
  const difyConfig = config;
  const datamateConfig = config;
  const idataConfig = config;
  const aidpConfig = config;
  const connectionScope = getKnowledgeBaseConnectionScope(toolType, config);

  const query = useQuery({
    queryKey: knowledgeBaseKeys.list(toolType || "default", connectionScope),
    queryFn: async () => {
      let kbs: KnowledgeBase[] = [];

      // Fetch knowledge bases based on tool type
      if (toolType === "datamate_search") {
        // Sync DataMate knowledge bases with optional URL from config
        const syncResult =
          await knowledgeBaseService.syncDataMateAndCreateRecords(
            datamateConfig?.serverUrl
          );
        if (syncResult.indices_info) {
          kbs = syncResult.indices_info.map((indexInfo: any) => {
            const stats = indexInfo.stats?.base_info || {};
            const kbId = indexInfo.name;
            const kbName = indexInfo.display_name || indexInfo.name;

            return {
              id: kbId,
              name: kbName,
              display_name: indexInfo.display_name || indexInfo.name,
              description: "DataMate knowledge base",
              documentCount: stats.doc_count || 0,
              chunkCount: stats.chunk_count || 0,
              createdAt: stats.creation_date || null,
              updatedAt: stats.update_date || stats.creation_date || null,
              embeddingModel: stats.embedding_model || "unknown",
              knowledge_sources: indexInfo.knowledge_sources || "datamate",
              ingroup_permission: indexInfo.ingroup_permission || "",
              group_ids: indexInfo.group_ids || [],
              store_size: stats.store_size || "",
              process_source: stats.process_source || "",
              avatar: "",
              chunkNum: 0,
              language: "",
              nickname: "",
              parserId: "",
              permission: indexInfo.permission || "",
              tokenNum: 0,
              source: "datamate",
              tenant_id: indexInfo.tenant_id,
            };
          });
        }
      } else if (toolType === "dify_search") {
        // For Dify, fetch knowledge bases using provided config
        if (difyConfig?.serverUrl && (difyConfig.apiKey || difyConfig.saved)) {
          // Don't catch error here - let it propagate to React Query so caller can handle it
          kbs = await knowledgeBaseService.getDifyKnowledgeBases(
            difyConfig.serverUrl,
            difyConfig.apiKey || "",
            difyConfig.saved
          );
          log.info("Dify knowledge bases fetched successfully:", kbs.length);
        } else {
          // No Dify config provided, return empty
          kbs = [];
        }
      } else if (toolType === "ragflow_search") {
        // For RAGFlow, fetch knowledge bases using provided config
        if (difyConfig?.serverUrl && difyConfig?.apiKey) {
          try {
            // Use RAGFlow /api/v1/datasets endpoint to list datasets
            kbs = await knowledgeBaseService.getRagflowKnowledgeBases(
              difyConfig.serverUrl,
              difyConfig.apiKey
            );
          } catch (error: any) {
            log.error("Failed to fetch RAGFlow knowledge bases:", error);
            kbs = [];
          }
        } else {
          kbs = [];
        }
      } else if (toolType === "idata_search") {
        // For iData, fetch knowledge bases using provided config
        if (
          idataConfig?.serverUrl &&
          (idataConfig.apiKey || idataConfig.saved) &&
          idataConfig?.userId &&
          idataConfig?.knowledgeSpaceId
        ) {
          try {
            kbs = await knowledgeBaseService.getIdataKnowledgeBases(
              idataConfig.serverUrl,
              idataConfig.apiKey || "",
              idataConfig.userId,
              idataConfig.knowledgeSpaceId,
              idataConfig.saved
            );
          } catch (error: any) {
            log.error("Failed to fetch iData knowledge bases:", error);
            // Show i18n error message to user
            showErrorToUser(error, t);
            kbs = [];
          }
        } else {
          // No iData config provided, return empty
          kbs = [];
        }
      } else if (toolType === "aidp_search") {
        try {
          const result = await knowledgeBaseService.getAidpKnowledgeBasesAll();
          kbs = knowledgeBaseService.mapAidpKnowledgeBasesToKnowledgeBases(
            result.value || []
          );
        } catch (error: any) {
          log.error("Failed to fetch AIDP knowledge bases:", error);
          showErrorToUser(error, t);
          throw error;
        }
      } else if (toolType === "ind_aidp_search") {
        if (aidpConfig?.serverUrl && aidpConfig?.apiKey) {
          try {
            kbs =
              await knowledgeBaseService.getIndependentAidpKnowledgeBasesAll(
                aidpConfig.serverUrl,
                aidpConfig.apiKey,
                aidpConfig.tenantId || "aidp"
              );
          } catch (error: any) {
            log.error(
              "Failed to fetch independent AIDP knowledge bases:",
              error
            );
            showErrorToUser(error, t);
            kbs = [];
          }
        }
      } else {
        // Default: knowledge_base_search or unknown - only get Nexent knowledge bases
        const result = await knowledgeBaseService.getKnowledgeBasesInfo(
          false,
          false,
          null,
          null,
          undefined,
          { strict: true }
        );
        kbs = result.knowledgeBases;
      }

      // Sort by updatedAt descending
      return kbs.sort((a, b) => {
        const dateA = a.updatedAt ? new Date(a.updatedAt).getTime() : 0;
        const dateB = b.updatedAt ? new Date(b.updatedAt).getTime() : 0;
        return dateB - dateA;
      });
    },
    enabled: !!toolType,
    staleTime: toolType === "aidp_search" ? 0 : 30_000,
    gcTime: 5 * 60_000, // Keep in cache for 5 minutes
    refetchOnMount: toolType === "aidp_search" ? "always" : false,
    refetchOnWindowFocus: false, // Don't refetch on window focus
    retry: 0, // Don't retry on failure - show error immediately
  });

  // Provide a method to clear knowledge bases cache (useful when sync fails)
  const clearKnowledgeBases = useCallback(() => {
    queryClient.setQueryData(
      knowledgeBaseKeys.list(toolType || "default", connectionScope),
      []
    );
  }, [queryClient, toolType, connectionScope]);

  return { ...query, clearKnowledgeBases };
}

/**
 * Prefetch knowledge bases for a specific tool type
 * Call this when the user navigates to the agent config page
 */
export function usePrefetchKnowledgeBases() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();

  const prefetchKnowledgeBases = useCallback(
    async (
      toolType:
        | "knowledge_base_search"
        | "dify_search"
        | "datamate_search"
        | "idata_search"
        | "haotian_search"
        | "ragflow_search"
        | "aidp_search"
        | "ind_aidp_search"
        | null,
      difyConfig?: {
        serverUrl?: string;
        apiKey?: string;
        userId?: string;
        knowledgeSpaceId?: string;
        tenantId?: string;
      }
    ) => {
      if (!toolType) return;

      await queryClient.prefetchQuery({
        queryKey: knowledgeBaseKeys.list(
          toolType,
          getKnowledgeBaseConnectionScope(toolType, difyConfig)
        ),
        queryFn: async () => {
          let kbs: KnowledgeBase[] = [];

          if (toolType === "datamate_search") {
            const syncResult =
              await knowledgeBaseService.syncDataMateAndCreateRecords();
            if (syncResult.indices_info) {
              kbs = syncResult.indices_info.map((indexInfo: any) => {
                const stats = indexInfo.stats?.base_info || {};
                return {
                  id: indexInfo.name,
                  name: indexInfo.display_name || indexInfo.name,
                  display_name: indexInfo.display_name || indexInfo.name,
                  description: "DataMate knowledge base",
                  documentCount: stats.doc_count || 0,
                  chunkCount: stats.chunk_count || 0,
                  createdAt: stats.creation_date || null,
                  updatedAt: stats.update_date || stats.creation_date || null,
                  embeddingModel: stats.embedding_model || "unknown",
                  knowledge_sources: indexInfo.knowledge_sources || "datamate",
                  ingroup_permission: indexInfo.ingroup_permission || "",
                  group_ids: indexInfo.group_ids || [],
                  store_size: stats.store_size || "",
                  process_source: stats.process_source || "",
                  avatar: "",
                  chunkNum: 0,
                  language: "",
                  nickname: "",
                  parserId: "",
                  permission: indexInfo.permission || "",
                  tokenNum: 0,
                  source: "datamate",
                  tenant_id: indexInfo.tenant_id,
                };
              });
            }
          } else if (toolType === "dify_search") {
            if (difyConfig?.serverUrl && difyConfig?.apiKey) {
              try {
                kbs = await knowledgeBaseService.getDifyKnowledgeBases(
                  difyConfig.serverUrl,
                  difyConfig.apiKey
                );
              } catch (error: any) {
                log.error("Failed to prefetch Dify knowledge bases:", error);
                // Show i18n error message to user
                showErrorToUser(error, t);
                kbs = [];
              }
            } else {
              kbs = [];
            }
          } else if (toolType === "idata_search") {
            if (
              difyConfig?.serverUrl &&
              difyConfig?.apiKey &&
              difyConfig?.userId &&
              difyConfig?.knowledgeSpaceId
            ) {
              try {
                kbs = await knowledgeBaseService.getIdataKnowledgeBases(
                  difyConfig.serverUrl,
                  difyConfig.apiKey,
                  difyConfig.userId,
                  difyConfig.knowledgeSpaceId
                );
              } catch (error: any) {
                log.error("Failed to prefetch iData knowledge bases:", error);
                // Show i18n error message to user
                showErrorToUser(error, t);
                kbs = [];
              }
            } else {
              kbs = [];
            }
          } else if (toolType === "ragflow_search") {
            if (difyConfig?.serverUrl && difyConfig?.apiKey) {
              try {
                kbs = await knowledgeBaseService.getRagflowKnowledgeBases(
                  difyConfig.serverUrl,
                  difyConfig.apiKey
                );
              } catch (error: any) {
                log.error("Failed to prefetch RAGFlow knowledge bases:", error);
                showErrorToUser(error, t);
                kbs = [];
              }
            } else {
              kbs = [];
            }
          } else if (toolType === "aidp_search") {
            try {
              const result =
                await knowledgeBaseService.getAidpKnowledgeBasesAll();
              kbs = knowledgeBaseService.mapAidpKnowledgeBasesToKnowledgeBases(
                result.value || []
              );
            } catch (error: any) {
              log.error("Failed to prefetch AIDP knowledge bases:", error);
              showErrorToUser(error, t);
              throw error;
            }
          } else if (toolType === "ind_aidp_search") {
            if (difyConfig?.serverUrl && difyConfig?.apiKey) {
              kbs =
                await knowledgeBaseService.getIndependentAidpKnowledgeBasesAll(
                  difyConfig.serverUrl,
                  difyConfig.apiKey,
                  difyConfig.tenantId || "aidp"
                );
            }
          } else {
            const result = await knowledgeBaseService.getKnowledgeBasesInfo(
              false,
              false,
              null,
              null,
              undefined,
              { strict: true }
            );
            kbs = result.knowledgeBases;
          }

          return kbs.sort((a, b) => {
            const dateA = a.updatedAt ? new Date(a.updatedAt).getTime() : 0;
            const dateB = b.updatedAt ? new Date(b.updatedAt).getTime() : 0;
            return dateB - dateA;
          });
        },
        staleTime: 30_000,
      });
    },
    [queryClient]
  );

  return { prefetchKnowledgeBases };
}

