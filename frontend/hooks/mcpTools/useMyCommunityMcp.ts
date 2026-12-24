// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { listMyCommunityMcpTools } from "@/services/mcpToolsService";
import type { CommunityMcpCard, McpTransportFilter } from "@/types/mcpTools";
import { FILTER_ALL, MCP_TOOLS_QUERY_KEYS } from "@/const/mcpTools";

export interface MyCommunityMcpFilters {
  search: string;
  transport: McpTransportFilter;
}

const INITIAL_FILTERS: MyCommunityMcpFilters = {
  search: "",
  transport: FILTER_ALL,
};

/**
 * Published tab: loads and filters "my community MCP" list. Edit/save/delete for
 * a single row lives in {@link usePublishedServiceDetailEdit} inside the detail modal.
 */
export function useMyCommunityMcp(enabled: boolean) {
  const [filters, setFilters] =
    useState<MyCommunityMcpFilters>(INITIAL_FILTERS);

  const query = useQuery({
    queryKey: [...MCP_TOOLS_QUERY_KEYS.myCommunity],
    enabled,
    queryFn: async () => {
      const result = await listMyCommunityMcpTools();
      return result.data.items;
    },
    staleTime: 30_000,
  });

  const items: CommunityMcpCard[] = useMemo(
    () => query.data ?? [],
    [query.data]
  );

  const filteredItems = useMemo(() => {
    const keyword = filters.search.trim().toLowerCase();
    return items.filter((item) => {
      if (keyword) {
        const tags = (item.tags || []).join(",").toLowerCase();
        const hit =
          (item.name || "").toLowerCase().includes(keyword) ||
          (item.description || "").toLowerCase().includes(keyword) ||
          tags.includes(keyword);
        if (!hit) return false;
      }
      if (
        filters.transport !== FILTER_ALL &&
        item.transportType !== filters.transport
      ) {
        return false;
      }
      return true;
    });
  }, [items, filters.search, filters.transport]);

  const updateFilter = <K extends keyof MyCommunityMcpFilters>(
    key: K,
    value: MyCommunityMcpFilters[K]
  ) => {
    setFilters((prev) => ({ ...prev, [key]: value }));
  };

  return {
    loading: query.isLoading,
    items,
    filteredItems,
    filters,
    updateFilter,
    search: filters.search,
    setSearch: (value: string) => updateFilter("search", value),
    refetch: query.refetch,
  };
}
