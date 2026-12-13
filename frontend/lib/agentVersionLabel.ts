// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export function formatAgentVersion(
  versionNo: number,
  versionName?: string | null
): string {
  const number = `v${versionNo}`;
  const name = versionName?.trim();
  return name ? `${number} · ${name}` : number;
}
