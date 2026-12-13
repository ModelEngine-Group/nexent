// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/**
 * Read-only history support for soft-deleted Agents.
 *
 * A deleted Agent is absent from the selectable agents list, so opening one of
 * its historical conversations cannot resolve a live Agent. These helpers build
 * a minimal placeholder Agent (never added to the selectable list) so the chat
 * area renders the conversation history read-only instead of the landing page.
 */

import { useCallback, useMemo, useSyncExternalStore } from "react";
import type { QueryClient } from "@tanstack/react-query";

import type { Agent } from "@/types/agentConfig";
import type {
  AgentConversationGroup,
  AgentConversationGroupPage,
} from "@/types/conversation";

/** Label/deletion metadata carried by a history group when opening a conversation. */
export interface HistoryAgentSelectionMeta {
  agentName?: string | null;
  agentDeleted?: boolean;
}

const GROUP_QUERY_KEYS = ["agentConversationGroups", "activeAgentConversationGroup"];

/**
 * Build a minimal read-only placeholder for a soft-deleted Agent. Only the
 * fields required by the Agent contract are populated; the deletion marker lets
 * the chat area disable the composer. The placeholder is used solely to open
 * history and must never enter the selectable agents list or landing cards.
 */
export function createDeletedAgentPlaceholder(
  agentId: number,
  agentName?: string | null
): Agent {
  const name = agentName?.trim() || `Agent #${agentId}`;
  return {
    id: String(agentId),
    name,
    display_name: name,
    description: "",
    model: "",
    max_step: 8,
    provide_run_summary: false,
    tools: [],
    is_available: false,
    is_deleted: true,
  };
}

/** True when the current selection is a soft-deleted Agent placeholder. */
export function isDeletedAgentSelection(
  agent: Agent | null | undefined
): boolean {
  return agent?.is_deleted === true;
}

/**
 * Resolve which Agent to select when opening a historical conversation. A live
 * Agent resolves to itself; a confirmed-deleted Agent resolves to a read-only
 * placeholder. An unconfirmed miss returns null so the normal path is unchanged.
 */
export function resolveHistoryAgentSelection(
  agents: readonly Agent[],
  agentId: number,
  meta?: HistoryAgentSelectionMeta
): Agent | null {
  const matched = agents.find((agent) => Number(agent.id) === agentId);
  if (matched) return matched;
  if (meta?.agentDeleted) {
    return createDeletedAgentPlaceholder(agentId, meta.agentName);
  }
  return null;
}

function groupsFromCacheData(data: unknown): AgentConversationGroup[] {
  if (!data || typeof data !== "object") return [];
  const pages = (data as { pages?: AgentConversationGroupPage[] }).pages;
  const pageList = Array.isArray(pages)
    ? pages
    : [data as AgentConversationGroupPage];
  const groups: AgentConversationGroup[] = [];
  for (const page of pageList) {
    if (!page) continue;
    groups.push(
      ...(page.items ?? []),
      ...(page.pinned_items ?? []),
      ...(page.included_items ?? [])
    );
  }
  return groups;
}

/**
 * Look up a history group's Agent label/deletion flag from the cached group
 * queries (regular pages and the active-group include). Aggregates every cached
 * entry for the Agent and keeps the most recently updated one, so a stale search
 * cache cannot mask a newer query; on equal timestamps a deleted flag wins to
 * stay conservatively read-only. Returns undefined when the group is not cached.
 */
export function findCachedHistoryAgentMeta(
  queryClient: QueryClient,
  agentId: number
): HistoryAgentSelectionMeta | undefined {
  let best: { meta: HistoryAgentSelectionMeta; updatedAt: number } | undefined;
  for (const key of GROUP_QUERY_KEYS) {
    const entries = queryClient.getQueriesData<unknown>({ queryKey: [key] });
    for (const [queryKey, data] of entries) {
      const updatedAt = queryClient.getQueryState(queryKey)?.dataUpdatedAt ?? 0;
      for (const group of groupsFromCacheData(data)) {
        if (group.agent_id !== agentId) continue;
        const meta: HistoryAgentSelectionMeta = {
          agentName: group.agent_name,
          agentDeleted: group.agent_deleted,
        };
        if (
          !best ||
          updatedAt > best.updatedAt ||
          (updatedAt === best.updatedAt &&
            meta.agentDeleted &&
            !best.meta.agentDeleted)
        ) {
          best = { meta, updatedAt };
        }
      }
    }
  }
  return best?.meta;
}

/**
 * Reactively read the deleted-Agent label for the active conversation's Agent.
 * Returns null while the Agent is live, unknown, or its group is not cached yet;
 * returns the deletion metadata once a cached group confirms the Agent is
 * deleted. Subscribes to the group caches so a refresh restore re-runs when the
 * sidebar finishes loading groups.
 */
export function useDeletedHistoryAgentMeta(
  queryClient: QueryClient,
  agentId: number | string | null | undefined
): HistoryAgentSelectionMeta | null {
  const numericId =
    agentId === null || agentId === undefined ? null : Number(agentId);
  const subscribe = useCallback(
    (onChange: () => void) =>
      queryClient.getQueryCache().subscribe((event) => {
        const key = event?.query?.queryKey;
        if (Array.isArray(key) && GROUP_QUERY_KEYS.includes(key[0] as string)) {
          onChange();
        }
      }),
    [queryClient]
  );
  const getSnapshot = useCallback(() => {
    if (numericId === null || !Number.isSafeInteger(numericId)) return "";
    const meta = findCachedHistoryAgentMeta(queryClient, numericId);
    // A stable string snapshot keeps useSyncExternalStore from re-rendering on
    // every cache event; the "1:" prefix marks a confirmed deletion.
    return meta?.agentDeleted ? `1:${meta.agentName ?? ""}` : "";
  }, [queryClient, numericId]);
  const snapshot = useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
  return useMemo(() => {
    if (!snapshot) return null;
    const name = snapshot.slice(2);
    return { agentDeleted: true, agentName: name || null };
  }, [snapshot]);
}