// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/**
 * Build the editor-entry toast copy for a failed Agent draft readback.
 * A deleted Agent (HTTP 404) gets a dedicated message; other failures keep
 * the original copy with the localized reason appended.
 */
export function draftLoadErrorMessage(
  error: Error,
  t: (key: string) => string,
  i18n: { exists: (key: string, options?: { ns?: string }) => boolean }
): string {
  if ((error as { code?: string }).code === "AGENT_DELETED") {
    return t("agentConfig.agents.agentDeleted");
  }
  const reason = error.message;
  const detail = reason
    ? i18n.exists(reason, { ns: "common" })
      ? t(reason)
      : reason
    : "";
  return `${t("agentConfig.agents.detailsLoadFailed")}${detail ? ` ${detail}` : ""}`;
}