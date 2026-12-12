// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { describe, expect, it } from "vitest";

import { draftLoadErrorMessage } from "../../app/[locale]/agents/[agentId]/draftLoadErrorMessage";
import { AgentDeletedError } from "@/hooks/agent/useAgentEditorDraft";

const COPY: Record<string, string> = {
  "agentConfig.agents.agentDeleted": "该智能体已被删除",
  "agentConfig.agents.detailsLoadFailed": "加载智能体详情失败:",
  "agentConfig.agents.detailsFetchFailed": "获取智能体详情失败，请稍后重试",
};

const t = (key: string) => COPY[key] ?? key;
const i18n = { exists: (key: string) => key in COPY };

describe("agent editor draft load failure copy", () => {
  it("uses the dedicated deleted-agent message for AGENT_DELETED", () => {
    expect(draftLoadErrorMessage(new AgentDeletedError(), t, i18n)).toBe(
      "该智能体已被删除"
    );
  });

  it("appends the localized reason for a translatable failure key", () => {
    const error = new Error("agentConfig.agents.detailsFetchFailed");
    expect(draftLoadErrorMessage(error, t, i18n)).toBe(
      "加载智能体详情失败: 获取智能体详情失败，请稍后重试"
    );
  });

  it("appends a raw reason when it is not a translation key", () => {
    const error = new Error("Network unavailable");
    expect(draftLoadErrorMessage(error, t, i18n)).toBe(
      "加载智能体详情失败: Network unavailable"
    );
  });

  it("keeps the original copy when the error has no reason", () => {
    expect(draftLoadErrorMessage(new Error(""), t, i18n)).toBe(
      "加载智能体详情失败:"
    );
  });
});