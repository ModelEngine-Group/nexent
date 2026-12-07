// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export interface MonitoringStatus {
  telemetry_enabled: boolean;
  provider: string;
  dashboard_url?: string | null;
  dashboard_allowed_roles?: string[];
  dashboard_port?: string | number | null;
  dashboard_path?: string | null;
}
