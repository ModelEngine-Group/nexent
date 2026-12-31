// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useState } from "react";
import {
  readPageSizePreference,
  writePageSizePreference,
} from "@/lib/pagination";

/**
 * Page size of one table, persisted per table key in localStorage so the
 * reader's choice survives a reload. Pair with PAGE_SIZE_OPTIONS in the
 * pagination props and reset the page to 1 whenever the size changes.
 */
export function useTablePageSize(
  tableKey: string
): [number, (pageSize: number) => void] {
  const [pageSize, setPageSizeState] = useState(() =>
    readPageSizePreference(tableKey)
  );
  const setPageSize = useCallback(
    (next: number) => {
      setPageSizeState(next);
      writePageSizePreference(tableKey, next);
    },
    [tableKey]
  );
  return [pageSize, setPageSize];
}
