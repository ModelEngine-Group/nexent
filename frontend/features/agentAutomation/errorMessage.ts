// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { TFunction } from "i18next";

import { ApiError } from "@/services/api";

const AUTOMATION_ERROR_KEYS: Record<string, string> = {
  AUTOMATION_ERROR: "agentAutomation.errors.generic",
  AUTOMATION_RUN_FAILED: "agentAutomation.errors.runFailed",
  AUTOMATION_RUN_TIMEOUT: "agentAutomation.errors.runTimeout",
  AUTOMATION_AGENT_DELETED: "agentAutomation.errors.agentDeleted",
  AUTOMATION_MODEL_UNAVAILABLE: "agentAutomation.errors.modelUnavailable",
  AUTOMATION_CAPABILITY_NOT_READY: "agentAutomation.errors.capabilityNotReady",
  AUTOMATION_CAPABILITY_UNAVAILABLE:
    "agentAutomation.errors.capabilityUnavailable",
  AUTOMATION_CAPABILITY_BINDING_INVALID:
    "agentAutomation.errors.capabilityBindingInvalid",
  AUTOMATION_SCHEDULE_INVALID: "agentAutomation.errors.scheduleInvalid",
  AUTOMATION_TASK_NOT_FOUND: "agentAutomation.errors.taskNotFound",
  AUTOMATION_CONVERSATION_ALREADY_BOUND:
    "agentAutomation.errors.conversationAlreadyBound",
};

export function translateAutomationErrorCode(
  code: string | number | null | undefined,
  t: (key: string) => string
): string | undefined {
  const key = AUTOMATION_ERROR_KEYS[String(code)];
  return key ? t(key) : undefined;
}

export function getProposalDeadlineError(error: unknown) {
  if (!(error instanceof ApiError)) return;
  const reason = error.details?.reason;
  if (
    error.code === "AUTOMATION_TASK_NOT_FOUND" &&
    reason === "PROPOSAL_EXPIRED"
  )
    return reason;
  if (
    error.code === "AUTOMATION_SCHEDULE_INVALID" &&
    reason === "EXECUTION_TIME_PASSED"
  )
    return reason;
}

export function getAutomationErrorMessage(
  error: unknown,
  t: TFunction,
  fallbackKey: string
): string {
  if (error instanceof ApiError) {
    if (getProposalDeadlineError(error) === "PROPOSAL_EXPIRED") {
      return t("agentAutomation.errors.proposalExpired");
    }
    if (error.code === "AUTOMATION_SCHEDULE_INVALID") {
      switch (error.details?.reason) {
        case "EXECUTION_TIME_PASSED":
          return t("agentAutomation.errors.executionTimePassed");
        case "INVALID_CRON_EXPRESSION":
          return t("agentAutomation.errors.invalidCron");
        case "INTERVAL_TOO_SHORT": {
          const minimum = error.details.min_interval_seconds;
          if (
            typeof minimum === "number" &&
            Number.isSafeInteger(minimum) &&
            minimum > 0
          ) {
            return t("agentAutomation.errors.intervalTooShort", { minimum });
          }
          break;
        }
        case "NO_FUTURE_FIRE_TIME":
          return t("agentAutomation.errors.noFutureFireTime");
        case "SCHEDULE_PARSE_FAILED":
          return t("agentAutomation.errors.scheduleParseFailed");
      }
    }
    return translateAutomationErrorCode(error.code, t) ?? t(fallbackKey);
  }
  return t(fallbackKey);
}
