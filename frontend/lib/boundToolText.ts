// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { getToolDisplayLocale } from "@/lib/utils";
import type { ToolText } from "@/services/resourceVersionService";

// null means a bound version has not been resolved. Never show a different
// version's catalog translation while waiting for it.
export function boundToolText(
  text: ToolText | null | undefined,
  original?: string,
  originalZh?: string,
  parameter?: string
) {
  if (text === null) return "";
  const raw = parameter ? text?.parameters[parameter] : text?.description;
  const path = parameter ? `inputs.${parameter}.description` : "description";
  const locale = getToolDisplayLocale();
  const label = text?.[`display_${locale}`]?.[path];
  if (label) return label;
  if (locale === "zh" && originalZh && (raw == null || raw === original)) {
    return originalZh;
  }
  return raw ?? original ?? "";
}
