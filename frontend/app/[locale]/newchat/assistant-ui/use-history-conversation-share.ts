// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useAui } from "@assistant-ui/react";
import { message } from "antd";
import { useTranslation } from "react-i18next";
import log from "@/lib/logger";
import { useConversationShareRequest } from "@/stores/conversationShare";

export function useHistoryConversationShare({
  conversationId,
  threadId,
  isRunning,
  agentId,
  onHistoryAgentSelected,
}: {
  conversationId: number;
  threadId?: string;
  isRunning: boolean;
  agentId?: number | null;
  onHistoryAgentSelected?: (agentId: number) => void;
}) {
  const aui = useAui();
  const { t } = useTranslation();
  const disabled =
    isRunning || !Number.isSafeInteger(conversationId) || conversationId <= 0;

  async function open() {
    if (disabled) return;
    const target = threadId ?? aui.threads.getState().mainThreadId;
    try {
      if (agentId != null) onHistoryAgentSelected?.(agentId);
      await aui.threads.switchToThread(target);
      const { mainThreadId, threadItems } = aui.threads.getState();
      // Opening server history can resolve its remote ID to a local thread ID.
      if (
        mainThreadId === target ||
        threadItems.some(
          (item) =>
            item.id === mainThreadId && item.remoteId === String(conversationId)
        )
      ) {
        useConversationShareRequest
          .getState()
          .setRequest({ threadId: mainThreadId, conversationId });
      }
    } catch (error) {
      const store = useConversationShareRequest.getState();
      if (store.request?.conversationId === conversationId) {
        store.setRequest(null);
      }
      log.error(
        "[ConversationShare] Failed to open history conversation:",
        error
      );
      message.error(t("chatInterface.shareCreateFailed"));
    }
  }

  return { disabled, open };
}
