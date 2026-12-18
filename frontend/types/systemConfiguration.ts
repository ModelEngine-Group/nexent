// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export type SystemConfigurationValue = number | boolean;
export type SystemConfigurationKind = "integer" | "number" | "boolean";
export type SystemConfigurationGroup =
  | "tenant"
  | "capacity"
  | "upload"
  | "runtime"
  | "scheduler"
  | "document"
  | "northbound"
  | "memory"
  | "visibility"
  | "integration";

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
  minimum: number | null;
  maximum: number | null;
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
