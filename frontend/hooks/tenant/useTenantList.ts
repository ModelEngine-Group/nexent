// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useQuery } from "@tanstack/react-query";
import { listTenants, Tenant } from "@/services/tenantService";
import log from "@/lib/logger";

export function useTenantList(params?: {
  page?: number;
  page_size?: number;
  enabled?: boolean;
}) {
  return useQuery({
    queryKey: ["tenants", params?.page ?? 1, params?.page_size ?? 20],
    enabled: params?.enabled ?? true,
    queryFn: async () => {
      log.info("[useTenantList] Fetching tenants with params:", params);
      const result = await listTenants(params);
      log.info("[useTenantList] Received result:", result);
      return result;
    },
    staleTime: 1000 * 60, // Cache for 1 minute
  });
}
