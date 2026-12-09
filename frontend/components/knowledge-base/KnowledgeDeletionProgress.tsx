// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { Alert } from "antd";
import { useTranslation } from "react-i18next";

import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { emitQuotaUsageChanged } from "@/lib/quotaEvents";
import knowledgeBaseService from "@/services/knowledgeBaseService";

export const KNOWLEDGE_DELETIONS_QUERY_KEY = ["knowledge-base-deletions"] as const;

export function KnowledgeDeletionProgress({ onCompleted }: { onCompleted: () => void }) {
  const { t } = useTranslation("common");
  const { user } = useAuthorizationContext();
  const previous = useRef<{ tenant?: string; actor?: string; active: number[] }>(null);
  const { data } = useQuery({
    queryKey: [...KNOWLEDGE_DELETIONS_QUERY_KEY, user?.tenantId, user?.id],
    enabled: Boolean(user?.tenantId && user?.id),
    queryFn: ({ signal }) => knowledgeBaseService.getActiveDeletions(signal),
    refetchInterval: (query) => query.state.data?.length ? 5_000 : false,
  });

  useEffect(() => {
    if (!data) return;
    const active = data.map((item) => item.knowledge_id);
    const earlier = previous.current;
    previous.current = { tenant: user?.tenantId, actor: user?.id, active };
    if (earlier?.tenant === user?.tenantId && earlier?.actor === user?.id &&
        earlier?.active.some((id) => !active.includes(id))) {
      emitQuotaUsageChanged();
      onCompleted();
    }
  }, [data, onCompleted, user?.id, user?.tenantId]);

  if (!data?.length) return null;
  return (
    <div className="space-y-2" aria-live="polite">
      {data.map((item) => (
        <Alert
          key={item.knowledge_id}
          type={item.status === "blocked" ? "warning" : "info"}
          title={item.display_name}
          description={t(
            item.status === "blocked"
              ? `knowledgeBase.deletion.reason.${item.reason ?? "reconciliation"}`
              : `knowledgeBase.deletion.phase.${item.phase}`
          )}
          showIcon
        />
      ))}
    </div>
  );
}
