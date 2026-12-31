// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { fetchWithAuth } from "@/lib/auth";
import { API_ENDPOINTS } from "@/services/api";
import type {
  NamedTokenUsageSelection,
  TokenUsageUserDetail,
  TokenUsageUsers,
} from "@/types/tokenUsageMonitoring";

function namedUsageParams(scope: NamedTokenUsageSelection) {
  const params = new URLSearchParams({
    tenant_id: scope.tenantId,
    start_date: scope.startDate,
    end_date: scope.endDate,
  });
  if (scope.resourceGroup) params.set("resource_group", scope.resourceGroup);
  return params;
}

export async function getTokenUsageUsers(
  scope: NamedTokenUsageSelection,
  filter: { search: string; page: number; pageSize: number },
  signal: AbortSignal
): Promise<TokenUsageUsers> {
  const params = namedUsageParams(scope);
  params.set("page", String(filter.page));
  params.set("page_size", String(filter.pageSize));
  if (filter.search) params.set("search", filter.search);
  const response = await fetchWithAuth(
    `${API_ENDPOINTS.operations.tokenUsageUsers}?${params}`,
    { signal }
  );
  return response.json();
}

export async function getTokenUsageUserDetail(
  scope: NamedTokenUsageSelection,
  userId: string,
  signal: AbortSignal
): Promise<TokenUsageUserDetail> {
  const params = namedUsageParams(scope);
  const response = await fetchWithAuth(
    `${API_ENDPOINTS.operations.tokenUsageUsers}/${encodeURIComponent(userId)}?${params}`,
    { signal }
  );
  return response.json();
}
