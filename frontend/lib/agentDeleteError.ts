// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { TFunction } from "i18next";
import { formatAgentVersion } from "@/lib/agentVersionLabel";
import { ApiError } from "@/services/api";

export function getAgentDeleteErrorMessage(error: unknown, t: TFunction) {
  if (!(error instanceof ApiError) || error.code !== "agent_version_in_use") {
    return t("businessLogic.config.error.agentDeleteFailed");
  }

  const references = error.details?.references;
  if (!Array.isArray(references) || references.length === 0) {
    return t("agent.collaborative.delete.inUse");
  }

  const labels = references.map((reference) => {
    const version =
      reference.version_no === 0
        ? t("agent.version.draftVersion")
        : formatAgentVersion(reference.version_no);
    return `${reference.display_name || `#${reference.agent_id}`} (${version})`;
  });
  return t("agent.collaborative.delete.inUseBy", {
    references: labels.join(", "),
  });
}
