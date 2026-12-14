// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { ReactNode } from "react";
import toolbarStyles from "@/components/common/ConversationToolbar.module.css";
import { ActionBarMorePrimitive } from "@assistant-ui/react";
import { App, Button } from "antd";
import { Copy } from "lucide-react";
import { useTranslation } from "react-i18next";
import { copyToClipboard } from "@/lib/clipboard";
import { ConversationArtifactsToolbarEntry } from "../ui/artifacts-panel";

function useConversationIdCopy(conversationId?: number) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  if (
    conversationId === undefined ||
    !Number.isSafeInteger(conversationId) ||
    conversationId < 1
  ) {
    return null;
  }

  const id = String(conversationId);
  const handleCopy = async () => {
    try {
      await copyToClipboard(id);
      void message.success(t("chat.thread.conversationIdCopied"));
    } catch {
      void message.error(t("chat.thread.conversationIdCopyFailed"));
    }
  };
  return { id, handleCopy };
}

export function ConversationToolbar({
  conversationId,
  leading,
}: {
  conversationId?: number;
  leading?: ReactNode;
}) {
  const { t } = useTranslation();
  const action = useConversationIdCopy(conversationId);
  if (!action && !leading) return <ConversationArtifactsToolbarEntry />;

  const copyLabel = action
    ? t("chat.thread.copyConversationId", { id: action.id })
    : undefined;

  return (
    <div
      data-slot="conversation-toolbar"
      className="relative flex min-h-12 shrink-0 flex-wrap items-center justify-end gap-x-3 px-4"
    >
      {leading && <div className={toolbarStyles.leading}>{leading}</div>}
      {action && (
        <Button
          type="text"
          size="small"
          className="max-w-full min-w-0 !text-xs !text-[var(--color-text-secondary)]"
          aria-label={copyLabel}
          title={copyLabel}
          onClick={action.handleCopy}
        >
          <span className="truncate">
            {t("chat.thread.conversationId")}:{" "}
            <span className="font-mono">{action.id}</span>
          </span>
          <Copy size={14} aria-hidden="true" className="shrink-0" />
        </Button>
      )}
      <ConversationArtifactsToolbarEntry className="!px-0" />
    </div>
  );
}

export function ConversationIdMenuItem({
  conversationId,
}: {
  conversationId?: number;
}) {
  const { t } = useTranslation();
  const action = useConversationIdCopy(conversationId);
  if (!action) return null;

  return (
    <ActionBarMorePrimitive.Item
      onSelect={() => void action.handleCopy()}
      className="aui-action-bar-more-item hover:bg-accent hover:text-accent-foreground focus:bg-accent focus:text-accent-foreground flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-sm outline-none select-none"
    >
      <Copy className="size-4" aria-hidden="true" />
      {t("chat.thread.copyConversationIdMenu")}
    </ActionBarMorePrimitive.Item>
  );
}
