// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export const RECENT_AGENT_IDS_KEY = "nexent_recent_agent_ids";

export function readSessionRecentAgentIds(): number[] {
  try {
    const stored = JSON.parse(
      window.sessionStorage.getItem(RECENT_AGENT_IDS_KEY) || "[]"
    );
    return Array.isArray(stored)
      ? stored.filter((id): id is number => Number.isSafeInteger(id) && id > 0)
      : [];
  } catch {
    return [];
  }
}
