// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { fetchWithAuth } from "@/lib/auth";
import { API_ENDPOINTS } from "@/services/api";
import type {
  LatencyMetric,
  LatencyResponse,
  LatencySelection,
} from "@/types/latencyMonitoring";

export async function getLatencyPercentiles(
  metric: LatencyMetric,
  selection: LatencySelection,
  signal: AbortSignal
): Promise<LatencyResponse> {
  const params = new URLSearchParams({
    metric,
    start_date: selection.startDate,
    end_date: selection.endDate,
  });
  const filters = {
    tenant_id: selection.tenantId,
    agent_id: selection.agentId,
    model_id: selection.modelId,
    resource_group: selection.resourceGroup,
    server_id: selection.serverId,
    server_type: selection.serverType,
    tool_name: selection.toolName,
  };
  for (const [name, value] of Object.entries(filters)) {
    if (value != null) params.set(name, String(value));
  }
  const response = await fetchWithAuth(
    `${API_ENDPOINTS.operations.latencyPercentiles}?${params}`,
    { signal }
  );
  return response.json();
}
