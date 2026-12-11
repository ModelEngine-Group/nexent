// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export function parseThinkingBudget(text: string): number | null | undefined {
  const input = text.trim();
  if (!input) return null;
  const match = /^(\d+)\s*([km])?$/i.exec(input);
  if (!match) return undefined;
  const unit = match[2]?.toUpperCase();
  const tokens = Number(match[1]) * (unit === "M" ? 1_000_000 : unit === "K" ? 1_000 : 1);
  return Number.isSafeInteger(tokens) ? tokens : undefined;
}

export function formatThinkingBudget(tokens: number | string | undefined): string {
  if (tokens === undefined || tokens === "") return "";
  const value = Number(tokens);
  if (value > 0 && value % 1_000_000 === 0) return `${value / 1_000_000}M`;
  if (value > 0 && value % 1_000 === 0) return `${value / 1_000}K`;
  return String(tokens);
}
