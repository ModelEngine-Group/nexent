// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { listMcpTools } from "@/services/mcpToolsService";
import { filterServiceCards } from "@/lib/mcpTools";
import type {
  McpServiceItem,
  McpSourceFilter,
  McpTransportFilter,
} from "@/types/mcpTools";
import { FILTER_ALL } from "@/const/mcpTools";
import { MCP_TOOLS_QUERY_KEYS } from "@/const/mcpTools";

export type McpServiceSourceFilter = McpSourceFilter;
export type McpServiceTransportFilter = McpTransportFilter;

export interface McpServicesFilters {
  search: string;
  source: McpSourceFilter;
  transport: McpTransportFilter;
}

const INITIAL_FILTERS: McpServicesFilters = {
  search: "",
  source: FILTER_ALL,
  transport: FILTER_ALL,
};

/**
 * Owns the cached list of MCP services + filter state. Keeps the page free of
 * fetch / derive / filter plumbing.
 */
export function useMcpServicesList() {
  const [filters, setFilters] = useState<McpServicesFilters>(INITIAL_FILTERS);

  const servicesQuery = useQuery({
    queryKey: [...MCP_TOOLS_QUERY_KEYS.services],
    queryFn: async () => {
      const result = await listMcpTools();
      return result.data;
    },
    staleTime: 30_000,
  });

  const services: McpServiceItem[] = useMemo(
    () => servicesQuery.data ?? [],
    [servicesQuery.data]
  );

  const filteredServices = useMemo(() => {
    const keywordFiltered = filterServiceCards(services, filters.search);
    return keywordFiltered.filter((item) => {
      if (filters.source !== FILTER_ALL && item.source !== filters.source)
        return false;
      if (
        filters.transport !== FILTER_ALL &&
        item.transportType !== filters.transport
      )
        return false;
      return true;
    });
  }, [services, filters.search, filters.source, filters.transport]);

  const updateFilter = <K extends keyof McpServicesFilters>(
    key: K,
    value: McpServicesFilters[K]
  ) => {
    setFilters((prev) => ({ ...prev, [key]: value }));
  };

  return {
    services,
    filteredServices,
    filters,
    updateFilter,
    loading: servicesQuery.isLoading,
    refetch: servicesQuery.refetch,
  };
}
