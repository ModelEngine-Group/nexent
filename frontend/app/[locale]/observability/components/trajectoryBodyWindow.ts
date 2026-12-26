// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  TRAJECTORY_BODY_PREVIEW_BYTES,
  TRAJECTORY_BODY_WINDOW_CHUNKS,
} from "@/const/trajectory";
import type { ContentChunk } from "@/types/trajectory";

interface Boundary {
  offset: number;
  previous?: Boundary;
}

export interface BodyWindow {
  chunks: ContentChunk[];
  before?: Boundary;
  windowed: boolean;
  lastOffset: number;
  next: number;
  complete: boolean;
}

/** Retain exact UTF-8 boundaries for reverse reads, never evicted payloads. */
export function advanceBodyWindow(
  current: BodyWindow | null,
  offset: number,
  value: ContentChunk,
  model: boolean
): BodyWindow {
  const backward = current?.before?.offset === offset;
  if (
    value.offset !== offset ||
    value.offset_unit !== "utf8_bytes" ||
    !Number.isSafeInteger(value.next_offset) ||
    value.next_offset !==
      offset + new TextEncoder().encode(value.text).length ||
    (!value.complete && value.next_offset === offset) ||
    (backward
      ? value.complete || value.next_offset !== current?.chunks[0].offset
      : offset !== (current?.next ?? 0))
  )
    throw { code: "invalid_parameters" };

  // Model bodies can show structured rows immediately, even for long replies.
  // Once we leave the prefix, a fragment must never be parsed as a whole JSON document.
  const windowed =
    !!current?.windowed ||
    value.next_offset > TRAJECTORY_BODY_PREVIEW_BYTES ||
    (!model && value.byte_count > TRAJECTORY_BODY_PREVIEW_BYTES);
  const chunks = current?.chunks.slice() ?? [];
  let before = current?.before;
  if (backward) {
    chunks.unshift(value);
    before = before?.previous;
    if (chunks.length > TRAJECTORY_BODY_WINDOW_CHUNKS) chunks.pop();
  } else {
    chunks.push(value);
    while (windowed && chunks.length > TRAJECTORY_BODY_WINDOW_CHUNKS) {
      before = { offset: chunks.shift()!.offset, previous: before };
    }
  }
  const last = chunks.at(-1)!;
  return {
    chunks,
    before,
    windowed,
    lastOffset: offset,
    next: last.next_offset,
    complete: last.complete,
  };
}
