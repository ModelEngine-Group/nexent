// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import i18next from "i18next";

export function formatStepLimitWarning(content: unknown): string {
  let payload = content;
  if (typeof content === "string") {
    try {
      payload = JSON.parse(content);
    } catch {
      payload = null;
    }
  }

  const completedSteps =
    payload && typeof payload === "object" && "completedSteps" in payload
      ? payload.completedSteps
      : undefined;
  if (
    typeof completedSteps === "number" &&
    Number.isSafeInteger(completedSteps) &&
    completedSteps >= 0
  ) {
    return i18next.t("chatStreamHandler.maxStepsNotification", {
      completedSteps,
      defaultValue: "Maximum step limit reached ({{completedSteps}} steps).",
    });
  }
  return i18next.t("chatStreamHandler.maxStepsReached", {
    defaultValue: "Maximum step limit reached.",
  });
}
