// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  UploadBatchRecord,
  UploadCapabilities,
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
  etaMinutes: number | null;
  percent: number;
  canClose: boolean;
}

export const summarizeUploadFiles = (
  files: Record<string, UploadFileRecord>,
  fileOrder: string[],
  batches: Record<string, UploadBatchRecord>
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
    etaMinutes: null,
    percent: 0,
    canClose: true,
  };

  for (const id of fileOrder) {
    const file = files[id];
    if (!file) continue;
    summary.total += 1;
    summary.totalBytes += file.size;
    switch (file.status) {
      case "queued":
        summary.queued += 1;
        summary.canClose = false;
        break;
      case "uploading":
        summary.uploading += 1;
        summary.canClose = false;
        break;
      case "success":
        summary.success += 1;
        summary.processedBytes += file.size;
        break;
      case "validation_failed":
        summary.validationFailed += 1;
        summary.processedBytes += file.size;
        break;
      case "upload_failed":
        summary.uploadFailed += 1;
        summary.processedBytes += file.size;
        if (file.retryable !== false) summary.retryableFailed += 1;
        break;
      case "cancelled":
        summary.cancelled += 1;
        summary.processedBytes += file.size;
        if (file.retryable !== false) summary.retryableFailed += 1;
        break;
      default:
        break;
    }
  }

  let bytesPerSecond = 0;
  for (const batch of Object.values(batches)) {
    if (batch.status !== "uploading") continue;
    summary.processedBytes += Math.min(
      batch.totalBytes,
      Math.max(0, batch.loadedBytes)
    );
    if (batch.loadedBytes >= batch.totalBytes) {
      for (const id of batch.fileIds) summary.processingFileIds.add(id);
    } else {
      bytesPerSecond += batch.bytesPerSecond ?? 0;
    }
  }

  const remainingBytes = summary.totalBytes - summary.processedBytes;
  if (bytesPerSecond > 0 && remainingBytes > 0) {
    summary.etaMinutes = Math.ceil(remainingBytes / bytesPerSecond / 60);
  }

  summary.active = summary.queued + summary.uploading;
  summary.percent =
    summary.totalBytes > 0
      ? Math.min(
          100,
          Math.round((summary.processedBytes / summary.totalBytes) * 100)
        )
      : 0;
  if (summary.total === 0) summary.canClose = false;
  // The XHR reaches 100% when the last byte is sent, but the backend may still
  // be parsing or forwarding the batch. Keep the bar short of 100 until every
  // file has a terminal result so "100%" never coexists with "uploading".
  if (!summary.canClose && summary.total > 0) {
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
