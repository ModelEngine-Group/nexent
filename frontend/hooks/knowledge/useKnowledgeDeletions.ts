// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { App } from "antd";
import { useTranslation } from "react-i18next";

import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { emitQuotaUsageChanged } from "@/lib/quotaEvents";
import knowledgeBaseService from "@/services/knowledgeBaseService";

export function useKnowledgeDeletions() {
  const { user } = useAuthorizationContext();
  const { message } = App.useApp();
  const { t } = useTranslation("common");
  const client = useQueryClient();
  const queryKey = [
    "knowledge-base-deletions",
    user?.tenantId,
    user?.id,
  ] as const;
  const enabled = Boolean(user?.tenantId && user?.id);
  const { data, dataUpdatedAt } = useQuery({
    queryKey,
    enabled,
    queryFn: ({ signal }) => knowledgeBaseService.getActiveDeletions(signal),
    refetchInterval: ({ state }) =>
      state.data?.some((item) => item.status === "pending") ? 5_000 : false,
  });

  const previous = useRef(new Map<number, string>());
  useEffect(() => {
    previous.current.clear();
  }, [user?.tenantId, user?.id]);

  useEffect(() => {
    if (!data) return;
    const active = new Map(
      data.map((item) => [item.knowledge_id, item.status])
    );
    if ([...previous.current.keys()].some((id) => !active.has(id))) {
      emitQuotaUsageChanged();
    }
    for (const item of data) {
      if (
        item.status === "blocked" &&
        previous.current.get(item.knowledge_id) !== "blocked"
      ) {
        message.warning(
          t("knowledgeBase.deletion.blocked", { name: item.display_name })
        );
      }
    }
    previous.current = active;
  }, [data, dataUpdatedAt, message, t]);

  // Remember even fast deletions that finish before the first status read.
  function trackDeletions(ids: number[]) {
    if (!enabled || !ids.length) return;
    for (const id of ids) previous.current.set(id, "pending");
    void client
      .cancelQueries({ queryKey })
      .then(() => client.invalidateQueries({ queryKey }));
  }

  return { deletions: data, trackDeletions };
}
