// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

const operations = ["email_receive", "email_send"] as const;

export function pruneMailEdits(
  edits: Record<string, unknown>,
  values: Record<string, unknown>
) {
  const result = { ...edits };
  for (const operation of operations) {
    if (values[operation + "_enabled"] !== false) continue;
    for (const key of Object.keys(result)) {
      if (key.startsWith(operation + "__")) delete result[key];
    }
  }
  return result;
}
