// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/** Repository paging is independent of viewport dimensions. */
export const REPOSITORY_PAGE_SIZE = 12;

export function resourceItemsPerPage(slots: number, hasCreateCard: boolean) {
  return hasCreateCard ? Math.max(1, slots - 1) : slots;
}
