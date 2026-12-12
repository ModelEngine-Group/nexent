// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export interface SkillDraftMetadata {
  name: string;
  description: string;
  tags: string[];
}

export function readSkillDraftMetadata(event: Partial<SkillDraftMetadata>): SkillDraftMetadata | null {
  const { name, description, tags } = event;
  if (typeof name !== "string" || !name.trim() ||
      typeof description !== "string" || !description.trim() ||
      !Array.isArray(tags) || tags.some((tag) => typeof tag !== "string")) {
    return null;
  }
  return { name, description, tags };
}
