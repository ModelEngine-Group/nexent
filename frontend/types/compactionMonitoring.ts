// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import type { MonitoringDateScope, MonitoringPublication } from "./operations";

export interface CompactionSelection extends MonitoringDateScope {
  agentId?: number | null;
  resourceGroup?: string;
}

export interface CompactionSummary extends MonitoringPublication {
  data: {
    known_turn_count: number;
    compressed_turn_count: number | null;
    compressed_turn_rate: number | null;
    applied_count: number | null;
    token_savings_amount?: string | null;
    token_savings_rate: number | null;
    savings_sample_count: number;
    sample_dates: string[];
  };
}
