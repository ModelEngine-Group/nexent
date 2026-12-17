// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/** Format an identity without changing its raw value or caller's fallback. */
export function getUserDisplayName(
  authProvider: string | undefined,
  casUsername: string | null | undefined,
  fallback: string
): string {
  return authProvider === "cas" && casUsername?.trim()
    ? casUsername.trim()
    : fallback;
}

export function isValidUsername(value: string): boolean {
  const username = value.trim();
  return (
    username.length > 0 &&
    Array.from(username).length <= 100 &&
    !/[@\p{C}\p{Z}]/u.test(username.replaceAll(" ", ""))
  );
}
