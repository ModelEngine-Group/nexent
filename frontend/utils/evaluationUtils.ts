// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/** Shared evaluation helpers — used across list, detail, and report views. */

/** Parse a score value from any storage format into a flat name→number map. */
export function parseScore(v: unknown): Record<string, number> {
  if (!v) return {};
  if (typeof v === "number") return { Score: v };
  if (typeof v === "string") {
    try {
      return JSON.parse(v);
    } catch {
      return {};
    }
  }
  if (typeof v === "object") return v as Record<string, number>;
  return {};
}

