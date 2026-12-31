// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import i18next from "i18next";

const firstTurnReasons = new Map([
  ["model_capacity_not_configured", "modelProfile.capacityNotConfigured"],
  ["model_not_available", "modelProfile.modelUnavailable"],
  ["model_unavailable", "modelProfile.modelUnavailable"],
  ["model_type_invalid", "modelProfile.modelUnavailable"],
  ["model_controls_invalid", "chat.runError.invalidModelParameters"],
  ["RUNTIME_SKILL_FORBIDDEN", "workbench.controls.skillsUnavailable"],
  [
    "RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE",
    "chat.runError.skillDependencyUnavailable",
  ],
  [
    "WORKBENCH_KNOWLEDGE_UNAVAILABLE",
    "nl2agent.resourceBinding.knowledgeUnavailable",
  ],
  ["WORKBENCH_CONFIG_VERSION_CONFLICT", "chat.runError.configurationChanged"],
  ["CHAT_METADATA_VERSION_CONFLICT", "chat.runError.configurationChanged"],
]);

export function firstTurnErrorMessage(code?: string) {
  const key = code && firstTurnReasons.get(code);
  return key ? i18next.t(key) : undefined;
}

interface RunErrorEvent {
  content?: string;
  error_code?: string;
  request_id?: string | null;
}

const reasons = new Map([
  ["NL2SKILL_INVALID_METADATA", "workbench.creation.invalidSkill"],
  ["NEXENT_TERMINAL_MISSING", "chat.runError.terminalMissing"],
  ["JIUWEN_INVALID_CLARIFICATION", "chat.runError.invalidClarification"],
  ["INVALID_TOOL_ARGUMENTS", "chat.runError.invalidToolArguments"],
  ["JIUWEN_EXECUTION_FAILED", "chat.runError.executionFailed"],
]);

export function describeConversationRunError(event: RunErrorEvent) {
  const code = event.error_code || event.content?.trim();
  const reason = code && reasons.get(code);
  if (!reason) return undefined;

  const content = event.content?.trim();
  return {
    text:
      code === "NEXENT_TERMINAL_MISSING" || !content || content === code
        ? i18next.t(reason)
        : content,
    reference: event.request_id || undefined,
  };
}
