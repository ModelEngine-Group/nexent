// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import type { MonitoringDateScope, MonitoringPublication } from "./operations";

export interface NamedTokenUsageSelection extends MonitoringDateScope {
  tenantId: string;
  resourceGroup: string;
}

export interface TokenUsageMetrics {
  input_tokens: string | null;
  output_tokens: string | null;
  total_tokens: string | null;
  request_count: number | null;
  eligible_request_count: number;
  reported_request_count: number;
  reporting_coverage: number | null;
}

export interface TokenUsageUser extends TokenUsageMetrics {
  user_id: string;
  username: string;
}

export interface TokenUsageUsers extends MonitoringPublication {
  data: { items: TokenUsageUser[]; total: number };
}

export interface TokenUsageUserDetail extends MonitoringPublication {
  data: {
    user_id: string;
    username: string;
    total: TokenUsageMetrics;
    daily: (TokenUsageMetrics & { statistic_date: string })[];
  };
}
