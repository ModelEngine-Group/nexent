// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import type { LatencyValues } from "./latencyMonitoring";
import type { MonitoringDateScope, MonitoringPublication } from "./operations";

export type McpCatalogService =
  | {
      service_id: number;
      name: string;
      type: "container" | "remote";
      group_ids: number[] | null;
      /** DB-derived tool directory; monitoring filters never live-connect. */
      tool_names?: string[];
    }
  | {
      service_id: null;
      name: string;
      type: "builtin";
      instance_count?: number;
      group_ids: number[] | null;
      tool_names?: string[];
    };

export type McpServerType =
  | "container"
  | "remote"
  | "api_convert"
  | "builtin"
  | "unknown";

export interface McpServiceFilter {
  service_id: number | null;
  name: string;
  type: McpServerType | null;
  group_ids?: number[] | null;
  /** DB-derived tool directory carried by monitoring catalog entries. */
  tool_names?: string[];
}

export interface McpMonitoringSelection extends MonitoringDateScope {
  groupIds: number[];
  resourceGroup?: string;
  serviceId: number | null;
  serverType: McpServerType | null;
  toolName: string | null;
}

export interface McpMonitoringSummary extends MonitoringPublication {
  data: {
    tool_count: number;
    request_count: number | null;
    /** Registered-only service counts; absent while older backends roll out. */
    current_service_count?: number;
    current_active_services?: number;
  };
}

interface McpDailyCalls {
  statistic_date: string;
  request_count: number | null;
}

export interface McpMonitoringTrend extends MonitoringPublication {
  data: McpDailyCalls[];
}

export interface McpMonitoringOverview extends MonitoringPublication {
  data: { calls_trend: McpDailyCalls[] };
}

export type McpMonitoringDimension = "services" | "tools";
export type McpMonitoringSort = "name" | "request_count" | "avg_duration_ms";

export interface McpMonitoringRow {
  latency_percentiles?: LatencyValues | null;
  tenant_id: string;
  mcp_server_id: number | null;
  mcp_server_name: string | null;
  mcp_server_type: McpServerType | null;
  tool_name?: string;
  active_tools?: number | null;
  metrics: {
    request_count: number | null;
    avg_duration_ms: number | null;
  };
}

export interface McpMonitoringListOptions {
  page: number;
  pageSize: number;
  search: string;
  sortBy: McpMonitoringSort;
  descending: boolean;
}

export interface McpMonitoringPage extends MonitoringPublication {
  data: { items: McpMonitoringRow[]; total: number };
}

export interface McpMonitoringRankings extends MonitoringPublication {
  data: McpMonitoringRow[];
}

export type McpMonitoringQueryKey = readonly [
  "mcpMonitoring",
  string,
  string,
  McpMonitoringSelection | null,
];
