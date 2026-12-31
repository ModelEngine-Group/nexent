// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useLayoutEffect } from "react";
import { ComposerPrimitive, useAui, useAuiState } from "@assistant-ui/react";
import { useTranslation } from "react-i18next";
import { Button } from "antd";
import { getConversationRetryTarget } from "@/lib/conversationRetry";

export function UserMessageEditComposer() {
  const { t } = useTranslation();
  const aui = useAui();
  const sourceId = useAuiState((state) => state.message.id);

  useLayoutEffect(() => {
    const source = getConversationRetryTarget(
      aui.thread().getState().messages,
      sourceId
    );
    if (!source) return;
    // Only the inline composer owns this link, including keyboard sends.
    const composer = aui.composer();
    const config = composer.getState().runConfig;
    composer.setRunConfig({
      ...config,
      custom: {
        ...config.custom,
        edited_from_message_id: source.retry_user_message_id,
      },
    });
  }, [aui, sourceId]);

  return (
    <ComposerPrimitive.Root
      aria-label={t("chat.thread.edit")}
      className="mx-auto flex w-full max-w-(--thread-max-width) flex-col gap-3 rounded-[20px] border border-[var(--color-border-separator)] bg-card p-3 shadow-sm sm:p-4"
      onKeyDown={(event) => {
        if (event.defaultPrevented) return;
        if (event.key === "Escape" && !event.nativeEvent.isComposing) {
          event.preventDefault();
          aui.composer().cancel();
        }
      }}
    >
      <ComposerPrimitive.Input
        autoFocus
        aria-label={t("chat.thread.edit")}
        rows={2}
        submitMode="ctrlEnter"
        className="min-h-16 max-h-80 w-full resize-none border-0 bg-transparent text-sm leading-6 text-foreground outline-none focus:ring-0 focus-visible:outline-none focus-visible:ring-0"
      />
      <div className="flex items-center justify-end gap-2">
        <ComposerPrimitive.Cancel asChild>
          <Button
            htmlType="button"
            className="border-[var(--color-border-separator)]! bg-white! hover:border-[var(--color-border)]!"
          >
            {t("common.cancel")}
          </Button>
        </ComposerPrimitive.Cancel>
        <ComposerPrimitive.Send asChild>
          <Button htmlType="button" type="primary">
            {t("chat.composer.send")}
          </Button>
        </ComposerPrimitive.Send>
      </div>
    </ComposerPrimitive.Root>
  );
}
