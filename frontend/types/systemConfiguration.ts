// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export type SystemConfigurationValue = number | boolean;
export type SystemConfigurationKind = "integer" | "number" | "boolean";
export type SystemConfigurationGroup =
  | "tenant"
  | "capacity"
  | "upload"
  | "runtime";

export interface SystemConfigurationItem {
  key: string;
  value: SystemConfigurationValue;
  default_value: SystemConfigurationValue;
  kind: SystemConfigurationKind;
  group: SystemConfigurationGroup;
  label_key: string;
  description_key: string;
  unit_key: string | null;
  effect_key: string;
  recommendation_available: boolean;
}

export interface SystemConfigurationListResponse {
  items: SystemConfigurationItem[];
  total: number;
}

export type SystemConfigurationChanges = Record<
  string,
  SystemConfigurationValue
>;

export interface SystemConfigurationSaveResponse {
  saved: true;
  items: SystemConfigurationItem[];
  notification: "published" | "degraded";
}
export interface SandboxNetworkRule {
  type: "ip" | "domain";
  address: string;
  port: number;
  remark?: string | null;
}

export interface SandboxNetworkAllowlist {
  rules: SandboxNetworkRule[];
  network_mode: "disabled" | "restricted" | "enabled";
  desired_version: number;
  applied_version: number | null;
  status: "inactive" | "pending" | "applied" | "failed";
  notification?: "published" | "degraded";
}
