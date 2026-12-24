// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useCallback, useContext, useEffect, useMemo, useState } from "react";
import { QueryClientContext } from "@tanstack/react-query";

import {
  fetchManagedDisplayText,
  fetchTools,
} from "@/services/agentConfigService";
import { getToolDisplayLocale } from "@/lib/utils";
import type { Tool, ToolDisplayTextPack } from "@/types/agentConfig";

/**
 * Resolve a registry tool name to its localized display name. Registry tools
 * read `/tool/list` display text; system-managed tools read the cached
 * `/tool/managed_display_text` map. Falls back to the raw name when absent.
 *
 * Degrades to the identity resolver when no QueryClientProvider is present so
 * presentational tool cards remain usable in isolation.
 */
export function useToolDisplayNames(enabled = true): (name: string) => string {
  const client = useContext(QueryClientContext);
  const [catalog, setCatalog] = useState<Tool[]>([]);
  const [managed, setManaged] = useState<Record<string, ToolDisplayTextPack>>(
    {}
  );
  const locale = getToolDisplayLocale();

  useEffect(() => {
    if (!enabled || !client) return;
    let active = true;
    void client
      .fetchQuery({
        queryKey: ["tools"],
        queryFn: async () => {
          const res = await fetchTools();
          return res.success ? ((res.data ?? []) as Tool[]) : [];
        },
        staleTime: 60_000,
      })
      .then((data) => {
        if (active) setCatalog(data);
      })
      .catch(() => {});
    void client
      .fetchQuery({
        queryKey: ["managed-display-text"],
        queryFn: fetchManagedDisplayText,
        staleTime: 60_000,
      })
      .then((data) => {
        if (active) setManaged(data);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [client, enabled]);

  const nameMap = useMemo(() => {
    const map = new Map<string, string>();
    if (!enabled) return map;
    for (const tool of catalog) {
      const entry = tool.display_text?.[locale];
      map.set(tool.name, entry?.display_name || tool.name);
    }
    for (const [name, pack] of Object.entries(managed)) {
      if (map.has(name)) continue;
      const entry = pack?.[locale];
      map.set(name, entry?.display_name || name);
    }
    return map;
  }, [catalog, managed, locale, enabled]);

  return useCallback((name: string) => nameMap.get(name) || name, [nameMap]);
}
