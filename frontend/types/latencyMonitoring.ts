// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import type { McpServerType } from "./mcpMonitoring";
import type { MonitoringDateScope } from "./operations";

export const latencyMetrics = {
  agent: ["agent_duration", "agent_ttft"],
  model: ["model_duration", "model_ttft"],
  mcp: ["mcp_duration"],
} as const;

export type LatencyResource = keyof typeof latencyMetrics;
export type LatencyMetric = (typeof latencyMetrics)[LatencyResource][number];

export interface LatencySelection extends MonitoringDateScope {
  agentId?: number | null;
  modelId?: number | null;
  resourceGroup?: string;
  serverId?: number | null;
  serverType?: McpServerType | null;
  toolName?: string | null;
}

export interface LatencyValues {
  sample_count: number;
  p50_ms: number | null;
  p95_ms: number | null;
  p99_ms: number | null;
}

export interface LatencyDay extends LatencyValues {
  statistic_date: string;
  has_facts: boolean;
}

export interface LatencyResponse {
  data: { summary: LatencyValues; days: LatencyDay[] };
}
