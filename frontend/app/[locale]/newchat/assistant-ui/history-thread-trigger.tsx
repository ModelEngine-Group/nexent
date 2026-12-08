// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { type ComponentProps } from "react";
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
        // composeEventHandlers runs this onClick before the primitive's switchTo,
        // so the selection (live Agent or deleted placeholder) is set first. Carry
        // the cached group meta; the page keeps its own fallback when unavailable.
        if (agentId !== null) {
          onAgentSelected?.(agentId, findCachedHistoryAgentMeta(queryClient, agentId));
        }
      }}
    />
  );
}
