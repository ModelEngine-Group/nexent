// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  UploadBatchRecord,
  UploadCapabilities,
  UploadCenterSnapshot,
  UploadFileRecord,
} from "@/types/uploadCenter";

export interface UploadBatchPlan {
  fileIds: string[];
  totalBytes: number;
  directory: string;
}

const relativeDirectory = (relativePath: string): string => {
  const normalized = relativePath
    .replaceAll("\\", "/")
    .replace(/^\/+|\/+$/g, "");
  const separator = normalized.lastIndexOf("/");
  return separator >= 0 ? normalized.slice(0, separator) : "";
};

const splitDirectory = (
  files: UploadFileRecord[],
  capabilities: UploadCapabilities,
  directory: string
): UploadBatchPlan[] => {
  const batches: UploadBatchPlan[] = [];
  let current: UploadFileRecord[] = [];
  let currentBytes = 0;

  const flush = () => {
    if (current.length === 0) return;
    batches.push({
      fileIds: current.map((file) => file.id),
      totalBytes: currentBytes,
      directory,
    });
    current = [];
    currentBytes = 0;
  };

  for (const file of files) {
    const exceedsCount = current.length >= capabilities.maxFilesPerBatch;
    const exceedsBytes =
      current.length > 0 &&
      currentBytes + file.size > capabilities.maxBytesPerBatch;

    if (exceedsCount || exceedsBytes) flush();

    current.push(file);
    currentBytes += file.size;

    // A single file larger than the normal batch budget gets a solo request;
    // the adapter has already checked the per-file hard limit.
    if (file.size > capabilities.maxBytesPerBatch) flush();
  }

  flush();
  return batches;
};

const directoryDepth = (path: string) => (path ? path.split("/").length : 0);

/** Send parents before descendants, preserving the order within each depth. */
export const buildUploadBatches = (
  files: UploadFileRecord[],
  capabilities: UploadCapabilities
): UploadBatchPlan[] => {
  const groups = new Map<string, UploadFileRecord[]>();
  for (const file of files) {
    const directory = capabilities.supportsRelativePaths
      ? relativeDirectory(file.relativePath)
      : "";
    const group = groups.get(directory);
    if (group) group.push(file);
    else groups.set(directory, [file]);
  }
  return Array.from(groups, ([directory, group]) =>
    splitDirectory(group, capabilities, directory)
  )
    .flat()
    .sort((a, b) => directoryDepth(a.directory) - directoryDepth(b.directory));
};

export interface UploadCenterSummary {
  total: number;
  queued: number;
  uploading: number;
  success: number;
  validationFailed: number;
  uploadFailed: number;
  cancelled: number;
  retryableFailed: number;
  active: number;
  totalBytes: number;
  processedBytes: number;
  processingFileIds: Set<string>;
  etaSeconds: number | null;
  percent: number;
  hasActiveFolder: boolean;
  canClose: boolean;
}

const INITIAL_SAMPLE_MS = 3000;
const FIRST_EXTENSION_MS = 15_000;
const REPEAT_EXTENSION_MS = 30_000;

// Derive the extension from elapsed time so throttled background tabs catch up.
const remainingWaitMs = (expectedMs: number, elapsedMs: number) => {
  const overdue = elapsedMs - expectedMs;
  if (overdue < 0) return -overdue;
  if (overdue < FIRST_EXTENSION_MS) return FIRST_EXTENSION_MS - overdue;
  return (
    REPEAT_EXTENSION_MS - ((overdue - FIRST_EXTENSION_MS) % REPEAT_EXTENSION_MS)
  );
};

/** Only one request sends at a time. Weight samples by browser send time. */
const queueSpeed = (
  sent: UploadCenterSnapshot["sent"],
  batch: UploadBatchRecord | undefined,
  now: number
) => {
  let bytes = sent?.bytes ?? 0;
  let durationMs = sent?.durationMs ?? 0;
  if (batch?.status === "uploading" && batch.startedAt !== undefined) {
    const elapsed = now - batch.startedAt;
    if (elapsed >= INITIAL_SAMPLE_MS && batch.loadedBytes > 0) {
      bytes += batch.loadedBytes;
      durationMs += elapsed;
    }
  }
  return durationMs > 0 ? (bytes * 1000) / durationMs : 0;
};

export const summarizeUploadFiles = (
  { files, fileOrder, batches, sent, forwarded }: UploadCenterSnapshot,
  now = performance.now()
): UploadCenterSummary => {
  const summary: UploadCenterSummary = {
    total: 0,
    queued: 0,
    uploading: 0,
    success: 0,
    validationFailed: 0,
    uploadFailed: 0,
    cancelled: 0,
    retryableFailed: 0,
    active: 0,
    totalBytes: 0,
    processedBytes: 0,
    processingFileIds: new Set(),
    etaSeconds: null,
    percent: 0,
    hasActiveFolder: false,
    canClose: false,
  };

  for (const id of fileOrder) {
    const file = files[id];
    if (!file) continue;
    summary.total += 1;
    summary.totalBytes += file.size;
    if (file.status === "queued" || file.status === "uploading") {
      summary[file.status] += 1;
      if (file.context.targetFolder) summary.hasActiveFolder = true;
      continue;
    }
    summary.processedBytes += file.size;
    if (file.status === "validation_failed") {
      summary.validationFailed += 1;
    } else if (file.status === "success") {
      summary.success += 1;
    } else {
      if (file.status === "cancelled") summary.cancelled += 1;
      else summary.uploadFailed += 1;
      if (file.retryable !== false) summary.retryableFailed += 1;
    }
  }

  const requests = Object.values(batches);
  const speed = queueSpeed(
    sent,
    requests.find((batch) => batch.status === "uploading"),
    now
  );
  const sendMsPerByte = speed > 0 ? 1000 / speed : 0;
  const serverMsPerByte = forwarded
    ? forwarded.durationMs / forwarded.bytes
    : sendMsPerByte;
  let pendingServerBytes = 0;
  let pendingMsPerByte = serverMsPerByte;
  let remainingMs = 0;
  for (const batch of requests) {
    const { totalBytes, loadedBytes, serverForwardsFiles } = batch;
    if (batch.status === "pending" || batch.status === "uploading") {
      remainingMs += (totalBytes - loadedBytes) * sendMsPerByte;
      if (serverForwardsFiles) pendingServerBytes += totalBytes;
      summary.processedBytes += serverForwardsFiles
        ? loadedBytes / 2
        : loadedBytes;
      continue;
    }
    if (batch.status !== "processing") continue;
    for (const id of batch.fileIds) summary.processingFileIds.add(id);
    if (!serverForwardsFiles) {
      summary.processedBytes += loadedBytes;
      continue;
    }

    const elapsedMs = Math.max(0, now - (batch.processingStartedAt ?? now));
    const expectedMs = totalBytes * serverMsPerByte;
    remainingMs += remainingWaitMs(expectedMs, elapsedMs);
    // This request is still running. Its wait is a lower bound for the
    // next batches, not a completed sample or a reason to rewind progress.
    if (totalBytes > 0 && elapsedMs > expectedMs) {
      pendingMsPerByte = elapsedMs / totalBytes;
    }
    const fraction = expectedMs > 0 ? Math.min(1, elapsedMs / expectedMs) : 0;
    summary.processedBytes += (loadedBytes + totalBytes * fraction) / 2;
  }
  if (speed > 0 && summary.queued + summary.uploading > 0) {
    summary.etaSeconds =
      (remainingMs + pendingServerBytes * pendingMsPerByte) / 1000;
  }

  summary.active = summary.queued + summary.uploading;
  summary.percent =
    summary.totalBytes > 0
      ? Math.min(
          100,
          Math.round((summary.processedBytes / summary.totalBytes) * 100)
        )
      : 0;
  summary.canClose = summary.total > 0 && summary.active === 0;
  // The XHR reaches 100% when the last byte is sent, but the backend may still
  // be parsing or forwarding the batch. Keep the bar short of 100 until every
  // file has a terminal result so "100%" never coexists with "uploading".
  if (summary.active > 0) {
    summary.percent = Math.min(summary.percent, 99);
  }
  return summary;
};

export const formatUploadBytes = (bytes: number): string => {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
};
