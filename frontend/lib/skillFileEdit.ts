// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/**
 * Return only file paths that were explicitly removed or renamed by the user.
 * Files missing from a generated draft are not deletions: the conversational
 * editor may intentionally replace the visible tab set while generating.
 */
export function getExplicitlyDeletedSkillFiles(
  explicitlyDeletedPaths: Iterable<string>,
  currentPaths: Iterable<string>
): string[] {
  const currentPathSet = new Set(currentPaths);
  const deletedPaths = new Set<string>();
  for (const path of explicitlyDeletedPaths) {
    const normalizedPath = path.trim();
    if (normalizedPath && !currentPathSet.has(normalizedPath)) {
      deletedPaths.add(normalizedPath);
    }
  }
  return [...deletedPaths];
}
