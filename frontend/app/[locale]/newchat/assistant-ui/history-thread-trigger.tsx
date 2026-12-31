// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { createContext, useContext, type ComponentProps } from "react";
import { ThreadListItemPrimitive, useAuiState } from "@assistant-ui/react";
import { useQueryClient } from "@tanstack/react-query";
import {
  resolveThreadAgentId,
  useThreadAgentOverrides,
} from "../adapter/thread-agent-registry";
import {
  findCachedHistoryAgentMeta,
  type HistoryAgentSelectionMeta,
} from "../deletedAgentHistory";

export const HistoryThreadSelectionContext = createContext<{
  select: (threadId: string, selected?: () => void) => Promise<void>;
  blocksSubmit: () => boolean;
} | null>(null);

export function HistoryThreadTrigger({
  onAgentSelected,
  ...props
}: ComponentProps<typeof ThreadListItemPrimitive.Trigger> & {
  onAgentSelected?: (agentId: number, meta?: HistoryAgentSelectionMeta) => void;
}) {
  const thread = useAuiState((state) => state.threadListItem);
  const metadataAgentId = useAuiState(
    (state) =>
      state.threads.threadItems.find((item) => item.id === thread.id)?.custom
        ?.agentId
  );
  const overrides = useThreadAgentOverrides();
  const queryClient = useQueryClient();
  const selection = useContext(HistoryThreadSelectionContext);
  return (
    <ThreadListItemPrimitive.Trigger
      {...props}
      onClick={(event) => {
        props.onClick?.(event);
        if (event.defaultPrevented) return;
        const agentId = resolveThreadAgentId(
          metadataAgentId,
          overrides[thread.id]
        );
        const selectAgent = () => {
          if (agentId !== null) {
            return onAgentSelected?.(agentId, findCachedHistoryAgentMeta(queryClient, agentId));
          }
        };
        if (selection) {
          event.preventDefault();
          void selection.select(thread.id, selectAgent);
          return;
        }
        selectAgent();
      }}
    />
  );
}
