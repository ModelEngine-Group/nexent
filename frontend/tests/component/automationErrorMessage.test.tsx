// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { describe, expect, it } from "vitest";

import { translateAutomationErrorCode } from "@/features/agentAutomation/errorMessage";

const COPY: Record<string, string> = {
  "agentAutomation.errors.agentDeleted": "绑定的智能体已被删除，任务无法执行",
  "agentAutomation.errors.modelUnavailable": "原会话没有可用模型，请选择模型后重试。",
};

const t = (key: string) => COPY[key] ?? key;

describe("automation error code translation", () => {
  it("maps the deleted-agent run error to its dedicated copy", () => {
    expect(translateAutomationErrorCode("AUTOMATION_AGENT_DELETED", t)).toBe(
      "绑定的智能体已被删除，任务无法执行"
    );
  });

  it("keeps existing error code mappings", () => {
    expect(translateAutomationErrorCode("AUTOMATION_MODEL_UNAVAILABLE", t)).toBe(
      "原会话没有可用模型，请选择模型后重试。"
    );
  });

  it("returns undefined for unknown or empty codes", () => {
    expect(translateAutomationErrorCode("SOMETHING_ELSE", t)).toBeUndefined();
    expect(translateAutomationErrorCode(null, t)).toBeUndefined();
    expect(translateAutomationErrorCode(undefined, t)).toBeUndefined();
  });
});