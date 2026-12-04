// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect } from "react";
import { useParams, useRouter } from "next/navigation";
import { conversationService } from "@/services/conversationService";
import type { ConversationDetailReader } from "@/types/conversation";
import log from "@/lib/logger";

/** Keep ordinary Agent and Workbench history links on their owning page. */
export function useConversationRouteGuard(
  expected: "agent_chat" | "workbench",
  loadDetail: ConversationDetailReader = conversationService.getById
) {
  const router = useRouter();
  const { locale } = useParams<{ locale: string }>();

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const rawId = params.get("conversation_id") ?? params.get("thread_id");
    const conversationId = Number(rawId);
    if (!rawId || !Number.isInteger(conversationId) || conversationId <= 0)
      return;

    let cancelled = false;
    void loadDetail(String(conversationId))
      .then((conversation) => {
        if (cancelled) return;
        const actual = conversation.workbench_config
          ? "workbench"
          : "agent_chat";
        if (actual === expected) return;
        const route = actual === "workbench" ? "workbench" : "newchat";
        // Pass an app-internal path: the Next.js router prepends the configured
        // basePath itself, so a manual withBasePath here would double it under
        // subpath deployments (e.g. /nexent/nexent/zh/workbench -> 404).
        router.replace(
          `/${locale}/${route}${window.location.search}${window.location.hash}`
        );
      })
      .catch((error) =>
        log.warn("Failed to resolve conversation entrypoint", error)
      );
    return () => {
      cancelled = true;
    };
  }, [expected, locale, router, loadDetail]);
}
