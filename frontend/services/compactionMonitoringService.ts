// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { fetchWithAuth } from "@/lib/auth";
import { API_ENDPOINTS } from "@/services/api";
import type {
  CompactionSelection,
  CompactionSummary,
} from "@/types/compactionMonitoring";

export async function getCompactionSummary(
  scope: CompactionSelection,
  signal: AbortSignal
): Promise<CompactionSummary> {
  const params = new URLSearchParams({
    start_date: scope.startDate,
    end_date: scope.endDate,
  });
  if (scope.tenantId !== null) params.set("tenant_id", scope.tenantId);
  if (scope.agentId != null) params.set("agent_id", String(scope.agentId));
  if (scope.resourceGroup) params.set("resource_group", scope.resourceGroup);
  const response = await fetchWithAuth(
    `${API_ENDPOINTS.operations.compactionSummary}?${params}`,
    { signal }
  );
  return response.json();
}
