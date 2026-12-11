// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { TFunction } from "i18next";
import { ApiError } from "@/services/api";

export function hostedAgentError(error: unknown, t: TFunction): string {
  const code =
    error instanceof ApiError
      ? error.code
      : typeof error === "string"
        ? error
        : null;
  const validation =
    error instanceof ApiError ? error.details?.field_errors : null;
  if (Array.isArray(validation) && validation[0]?.field) {
    return t("hostedAgent.errors.field", { field: validation[0].field });
  }
  if (code !== null) {
    return t(`hostedAgent.errors.${code}`, {
      defaultValue: t("hostedAgent.errors.other", { code }),
    });
  }
  return error instanceof Error
    ? error.message
    : t("hostedAgent.errors.unknown");
}
