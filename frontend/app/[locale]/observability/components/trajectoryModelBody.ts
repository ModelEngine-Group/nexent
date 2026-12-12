// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export type ModelTableUnavailable =
  "tableUnsupportedFormat" | "tablePreviewLimit";

export type ModelTableRows<Row> =
  { rows: Row[] } | { unavailable: ModelTableUnavailable };

export function parseModelBodyJson(source: string): unknown {
  const value: unknown = JSON.parse(source);
  if (typeof value !== "string") return value;
  const first = value.trimStart()[0];
  if (first !== "{" && first !== "[") return value;
  try {
    return JSON.parse(value) as unknown;
  } catch {
    return value;
  }
}
