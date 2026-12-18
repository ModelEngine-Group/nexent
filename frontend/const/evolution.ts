// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { ComponentId } from "@/types/evolution";
export const SCOPE_GROUPS: Record<"prompt" | "skill" | "tool", ComponentId[]> =
  {
    prompt: ["prompt"],
    skill: ["skill_description", "skill_content", "skill_script"],
    tool: ["tool_description", "tool_parameter_description", "tool_config"],
  };
export const VALIDATION_GROUPS = [
  "positive",
  "varied_input",
  "negative",
  "regression",
] as const;
export const TASK_STATES = [
  "queued",
  "running",
  "pending_review",
  "pending_publish",
  "published",
  "waiting_confirmation",
  "draft",
  "mounted",
  "unbound",
  "stale",
  "no_improvement",
  "failed",
  "cancelled",
  "dismissed",
  "completed",
] as const;
