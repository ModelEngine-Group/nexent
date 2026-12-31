// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useCallback, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { recordKey } from "@/lib/trajectory";
import { ApiError } from "@/services/api";
import { trajectoryService } from "@/services/trajectoryService";
import type { RecordsPage, RecordsRequest } from "@/types/trajectory";

interface PageProgress {
  loaded: number;
  total: number;
}

async function loadRecords(
  params: RecordsRequest,
  signal: AbortSignal,
  report: (value: PageProgress | null) => void
): Promise<RecordsPage> {
  const { page = 1, page_size: pageSize = 10 } = params;
  const start = (page - 1) * pageSize;
  const items: RecordsPage["items"] = [];
  const seen = new Set<string>();
  let first: RecordsPage | undefined;
  let limit = pageSize;
  report(null);
  for (;;) {
    signal.throwIfAborted();
    const offset = start + items.length;
    let size = Math.min(limit, pageSize - items.length);
    // The API only accepts page numbers. Keep each subpage exactly aligned.
    while (size > 1 && offset % size !== 0) size--;
    const partPage = offset / size + 1;
    if (partPage > 1_000_000)
      throw new ApiError("record_page_budget_exceeded", "Page limit reached");
    let part: RecordsPage;
    try {
      part = await trajectoryService.records(
        size === pageSize
          ? params
          : { ...params, page: partPage, page_size: size },
        signal
      );
    } catch (error) {
      signal.throwIfAborted();
      if (
        !error ||
        typeof error !== "object" ||
        !("code" in error) ||
        error.code !== "record_page_budget_exceeded"
      )
        throw error;
      if (size === 1)
        throw new ApiError("record_too_large", "Record exceeds page limit");
      limit = Math.floor(size / 2);
      continue;
    }
    signal.throwIfAborted();
    if (size === pageSize) return part;
    first ??= part;
    if (
      part.page !== partPage ||
      part.page_size !== size ||
      !Number.isSafeInteger(part.total) ||
      part.total < 0 ||
      part.total !== first.total ||
      part.summary.scope_type !== first.summary.scope_type ||
      part.summary.scope_id !== first.summary.scope_id ||
      part.summary.source_revision !== first.summary.source_revision ||
      part.items.length !== Math.min(size, Math.max(0, part.total - offset))
    )
      throw new ApiError("snapshot_reset", "Record page changed");
    for (const item of part.items) {
      const key =
        params.view === "conversation" ? recordKey(item) : item.trajectory_id;
      if (key && seen.has(key))
        throw new ApiError("snapshot_reset", "Repeated record");
      if (key) seen.add(key);
      items.push(item);
    }
    const total = Math.min(pageSize, Math.max(0, first.total - start));
    if (items.length === total)
      return { ...first, page, page_size: pageSize, items };
    report({ loaded: items.length, total });
  }
}

export function useTrajectoryRecords(scope: string, params: RecordsRequest) {
  const [revision, setRevision] = useState(0);
  const [progress, setProgress] = useState<PageProgress | null>(null);
  const result = useQuery({
    queryKey: ["trajectory-records", scope, params, revision],
    queryFn: ({ signal }) => loadRecords(params, signal, setProgress),
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const refresh = useCallback(() => {
    setRevision((value) => value + 1);
  }, []);
  return { ...result, refresh, progress: result.isFetching ? progress : null };
}
