// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { ApiError } from "@/services/api";
import type {
  ContentChunk,
  SnapshotPage,
  SnapshotPreparation,
} from "@/types/trajectory";

function replicaAdvanced(
  {
    catchup_id: id,
    catchup_bytes: offset,
    processed_bytes,
  }: SnapshotPreparation,
  offsets: Map<string, number>
): boolean {
  if (
    typeof id !== "string" ||
    !id.trim() ||
    typeof offset !== "number" ||
    !Number.isSafeInteger(offset) ||
    offset <= 0 ||
    offset > processed_bytes
  )
    return false;
  const prior = offsets.get(id);
  // Repeated cache eviction must not keep a stalled read alive indefinitely.
  if ((prior === undefined && offsets.size >= 8) || offset <= (prior ?? 0))
    return false;
  offsets.set(id, offset);
  return true;
}

/** Continue an authorized page or content range, retaining the caller's original request. */
export async function readPreparedTrajectory<
  T extends SnapshotPage | ContentChunk,
>(
  request: (resumeCursor?: string) => Promise<T | SnapshotPreparation>,
  signal?: AbortSignal,
  report?: (percent: number) => void
): Promise<T> {
  let previous: SnapshotPreparation | undefined;
  let stalled = 0;
  const offsets = new Map<string, number>();
  for (;;) {
    signal?.throwIfAborted();
    const response = await request(previous?.resume_cursor);
    signal?.throwIfAborted();
    if (!("preparing" in response)) return response;
    const {
      processed_bytes: loaded,
      total_bytes: total,
      resume_cursor,
    } = response;
    if (loaded !== previous?.processed_bytes) {
      offsets.clear();
      stalled = 0;
    } else {
      stalled = replicaAdvanced(response, offsets) ? 0 : stalled + 1;
    }
    if (
      response.preparing !== true ||
      !Number.isSafeInteger(loaded) ||
      !Number.isSafeInteger(total) ||
      total <= 0 ||
      loaded < 0 ||
      loaded > total ||
      typeof resume_cursor !== "string" ||
      !resume_cursor.trim() ||
      (previous &&
        (previous.total_bytes !== total ||
          loaded < previous.processed_bytes)) ||
      stalled > 12
    )
      throw new ApiError(
        "snapshot_progress_invalid",
        "Invalid snapshot progress"
      );
    report?.(Math.min(99, Math.floor((100 * loaded) / total)));
    previous = response;
    await new Promise<void>((resolve) =>
      setTimeout(resolve, stalled ? 250 : 0)
    );
  }
}
