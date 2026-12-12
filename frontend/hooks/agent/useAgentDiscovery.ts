// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { queryOptions, useQuery } from "@tanstack/react-query";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import {
  fetchAgentDiscoveryPage,
  fetchPublishedAgentForChat,
} from "@/services/agentConfigService";
import type { AgentDiscoveryRequest } from "@/types/agentConfig";

export const recentAgentDiscoveryQueryKey = [
  "publishedAgentsList",
  "discovery",
  "recent",
];

export function useAgentDiscovery(
  request: AgentDiscoveryRequest,
  enabled = true
) {
  const { user } = useAuthorizationContext();
  return useQuery({
    queryKey: [
      "publishedAgentsList",
      "discovery",
      request.tab,
      user?.tenantId,
      user?.id,
      request,
    ],
    queryFn: ({ signal }) => fetchAgentDiscoveryPage(request, signal),
    enabled,
    staleTime: 30_000,
  });
}

export function publishedAgentForChatOptions(
  identity: string,
  agentId: number | null
) {
  return queryOptions({
    queryKey: ["publishedAgentsList", "chat-detail", identity, agentId],
    queryFn: ({ signal }) =>
      agentId === null
        ? Promise.resolve(null)
        : fetchPublishedAgentForChat(agentId, signal),
    enabled: agentId !== null,
    staleTime: 60_000,
    retry: false,
  });
}
