// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { SelectProps } from "antd/es/select";

/** Page-size options shared by the paginated resource tables. */
export const PAGE_SIZE_OPTIONS = [10, 12, 20, 30, 50];

/**
 * Props for a table pagination's page-size select (`showSizeChanger`).
 *
 * antd 6 hardcodes `showSearch` on this select, which keeps its internal
 * a11y input editable — after the dropdown is used, a blinking caret stays
 * in the "N 条/页" box until focus moves elsewhere. Page sizes are short
 * fixed lists, so search adds nothing: disabling it keeps the input
 * read-only (no caret) while keyboard access (Tab, arrows, Enter) still
 * works.
 */
export const PAGE_SIZE_SELECT_PROPS: SelectProps = { showSearch: false };

/** Rows per page before the reader picks a size. */
export const DEFAULT_PAGE_SIZE = 10;

/** localStorage namespace of the per-table page-size preferences. */
const STORAGE_PREFIX = "nexent-table-page-size:";

/**
 * Read the persisted page size of one table. Missing, foreign or invalid
 * values fall back to the default so a stale preference never breaks paging.
 */
export function readPageSizePreference(tableKey: string): number {
  if (typeof window === "undefined") return DEFAULT_PAGE_SIZE;
  try {
    const raw = window.localStorage.getItem(STORAGE_PREFIX + tableKey);
    const value = raw === null ? Number.NaN : Number(raw);
    return PAGE_SIZE_OPTIONS.includes(value) ? value : DEFAULT_PAGE_SIZE;
  } catch {
    // Storage can be unavailable (privacy mode, blocked cookies); the
    // default still works.
    return DEFAULT_PAGE_SIZE;
  }
}

/** Persist the page size of one table; storage failures are best-effort. */
export function writePageSizePreference(
  tableKey: string,
  pageSize: number
): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(STORAGE_PREFIX + tableKey, String(pageSize));
  } catch {
    // Ignore quota/security errors: persistence must never break the table.
  }
}
