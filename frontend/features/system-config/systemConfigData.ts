// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  SystemConfigurationGroup,
  SystemConfigurationItem,
  SystemConfigurationValue,
} from "@/types/systemConfiguration";

export type ConfigGroupId = SystemConfigurationGroup;
export type ConfigValue = SystemConfigurationValue;
export type ConfigItem = SystemConfigurationItem;

export interface ConfigGroup {
  id: ConfigGroupId;
  labelKey: string;
  descriptionKey: string;
}

export const CONFIG_GROUPS: ConfigGroup[] = [
  {
    id: "tenant",
    labelKey: "systemConfig.group.tenant",
    descriptionKey: "systemConfig.group.tenantDesc",
  },
  {
    id: "capacity",
    labelKey: "systemConfig.group.capacity",
    descriptionKey: "systemConfig.group.capacityDesc",
  },
  {
    id: "upload",
    labelKey: "systemConfig.group.upload",
    descriptionKey: "systemConfig.group.uploadDesc",
  },
  {
    id: "runtime",
    labelKey: "systemConfig.group.runtime",
    descriptionKey: "systemConfig.group.runtimeDesc",
  },
  {
    id: "scheduler",
    labelKey: "systemConfig.group.scheduler",
    descriptionKey: "systemConfig.group.schedulerDesc",
  },
  {
    id: "document",
    labelKey: "systemConfig.group.document",
    descriptionKey: "systemConfig.group.documentDesc",
  },
  {
    id: "northbound",
    labelKey: "systemConfig.group.northbound",
    descriptionKey: "systemConfig.group.northboundDesc",
  },
  {
    id: "memory",
    labelKey: "systemConfig.group.memory",
    descriptionKey: "systemConfig.group.memoryDesc",
  },
  {
    id: "visibility",
    labelKey: "systemConfig.group.visibility",
    descriptionKey: "systemConfig.group.visibilityDesc",
  },
  {
    id: "integration",
    labelKey: "systemConfig.group.integration",
    descriptionKey: "systemConfig.group.integrationDesc",
  },
];

export function validateConfigValue(
  item: ConfigItem,
  value: ConfigValue | null
): string | null {
  if (value === null || value === undefined)
    return "systemConfig.error.required";
  if (item.kind === "boolean") return null;
  if (typeof value !== "number" || !Number.isFinite(value))
    return item.kind === "integer"
      ? "systemConfig.error.integer"
      : "systemConfig.error.number";
  if (item.kind === "integer" && !Number.isInteger(value)) {
    return "systemConfig.error.integer";
  }
  if (
    (item.minimum !== null && value < item.minimum) ||
    (item.maximum !== null && value > item.maximum)
  )
    return "systemConfig.error.range";
  if (item.minimum === null && item.maximum === null && value <= 0)
    return item.kind === "integer"
      ? "systemConfig.error.positiveInteger"
      : "systemConfig.error.positiveNumber";
  return null;
}
