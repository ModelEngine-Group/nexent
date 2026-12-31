// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { describe, expect, it } from "vitest";

import type { TFunction } from "i18next";
import { ApiError } from "@/services/api";
import {
  getAutomationErrorMessage,
  translateAutomationErrorCode,
} from "@/features/agentAutomation/errorMessage";

const COPY: Record<string, string> = {
  "agentAutomation.errors.agentDeleted": "绑定的智能体已被删除，任务无法执行",
  "agentAutomation.errors.modelUnavailable":
    "原会话没有可用模型，请选择模型后重试。",
};

const t = (key: string) => COPY[key] ?? key;

describe("automation error code translation", () => {
  it.each([
    ["EXECUTION_TIME_PASSED", "executionTimePassed"],
    ["INVALID_CRON_EXPRESSION", "invalidCron"],
    ["SCHEDULE_PARSE_FAILED", "scheduleParseFailed"],
    ["NO_FUTURE_FIRE_TIME", "noFutureFireTime"],
    ["INTERVAL_TOO_SHORT", "scheduleInvalid"],
    ["UNKNOWN", "scheduleInvalid"],
  ])("localizes %s without exposing server diagnostics", (reason, expected) => {
    const error = new ApiError(
      "AUTOMATION_SCHEDULE_INVALID",
      "raw diagnostic",
      { reason }
    );
    expect(getAutomationErrorMessage(error, t as TFunction, "fallback")).toBe(
      `agentAutomation.errors.${expected}`
    );
  });

  it("uses the server minimum and distinguishes expired proposals from missing tasks", () => {
    const translate = ((key: string, args?: { minimum: number }) =>
      args ? `${key} ${args.minimum}` : key) as TFunction;
    const error = new ApiError(
      "AUTOMATION_SCHEDULE_INVALID",
      "raw diagnostic",
      {
        reason: "INTERVAL_TOO_SHORT",
        min_interval_seconds: 120,
      }
    );
    expect(getAutomationErrorMessage(error, translate, "fallback")).toBe(
      "agentAutomation.errors.intervalTooShort 120"
    );
    const expired = new ApiError(
      "AUTOMATION_TASK_NOT_FOUND",
      "raw diagnostic",
      { reason: "PROPOSAL_EXPIRED" }
    );
    expect(getAutomationErrorMessage(expired, translate, "fallback")).toBe(
      "agentAutomation.errors.proposalExpired"
    );
    expect(
      getAutomationErrorMessage(
        new ApiError("OTHER", "raw diagnostic"),
        translate,
        "fallback"
      )
    ).toBe("fallback");
  });

  it("maps the deleted-agent run error to its dedicated copy", () => {
    expect(translateAutomationErrorCode("AUTOMATION_AGENT_DELETED", t)).toBe(
      "绑定的智能体已被删除，任务无法执行"
    );
  });

  it("keeps existing error code mappings", () => {
    expect(
      translateAutomationErrorCode("AUTOMATION_MODEL_UNAVAILABLE", t)
    ).toBe("原会话没有可用模型，请选择模型后重试。");
  });

  it("returns undefined for unknown or empty codes", () => {
    expect(translateAutomationErrorCode("SOMETHING_ELSE", t)).toBeUndefined();
    expect(translateAutomationErrorCode(null, t)).toBeUndefined();
    expect(translateAutomationErrorCode(undefined, t)).toBeUndefined();
  });
});
