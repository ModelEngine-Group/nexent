// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { TFunction } from "i18next";

/** Agent-like object that may include prompts_hidden from /agent/search_info. */
export type AgentPromptVisibilitySource = {
  prompts_hidden?: boolean;
  prompt?: string | null;
};

export function isAgentPromptsHidden(
  agent: AgentPromptVisibilitySource | null | undefined
): boolean {
  return agent?.prompts_hidden === true;
}

