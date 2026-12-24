// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  buildUploadBatches,
  summarizeUploadFiles,
} from "@/lib/uploadCenter/batching";
import type {
  UploadBatchContext,
  UploadBatchRecord,
  UploadBatchFile,
  UploadBatchResult,
  UploadCenterSnapshot,
  UploadEnqueueInput,
  UploadFileRecord,
  UploadJobRecord,
  UploadTransport,
} from "@/types/uploadCenter";

const EMPTY_SNAPSHOT: UploadCenterSnapshot = {
  files: {},
  fileOrder: [],
  jobs: {},
  batches: {},
  cancelling: false,
};

const PROGRESS_NOTIFY_INTERVAL_MS = 100;
const CANCELLED_FILE: Partial<UploadFileRecord> = {
  status: "cancelled",
  error: undefined,
  errorKey: "uploadCenter.statusCancelled",
  errorParams: undefined,
  retryable: true,
};

/**
 * Framework-agnostic upload queue.
 *
 * One store lives for the whole browser session. Files are the persisted unit
 * of the UI, while batches are the unit sent to the backend. The provider
 * subscribes with useSyncExternalStore so progress updates do not re-render
 * the whole application tree.
 */
export class UploadCenterStore {
  private snapshot: UploadCenterSnapshot = EMPTY_SNAPSHOT;
  private listeners = new Set<() => void>();
  private queue: string[] = [];
  private controllers = new Map<string, AbortController>();
  private transports = new Map<string, UploadTransport>();
  private callbacks = new Map<string, () => void>();
  private completedCallbacks = new Set<string>();
  private draining = false;
  private idCounter = 0;
  private lastProgressNotify = 0;
  // Successful uploads may share a directory across jobs in the same tab.
  private readonly directories = new Map<string, Set<string>>();

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getSnapshot = (): UploadCenterSnapshot => this.snapshot;

  getSummary() {
    return summarizeUploadFiles(this.snapshot);
  }

  isActive(): boolean {
    return this.getSummary().active > 0;
  }

  canClose(): boolean {
    return this.getSummary().canClose;
  }

  private activeSamples() {
    const { sent, forwarded } = this.snapshot;
    return this.isActive()
      ? { sent, forwarded }
      : { sent: undefined, forwarded: undefined };
  }

  private makeId(prefix: string): string {
    this.idCounter += 1;
    return `${prefix}-${Date.now()}-${this.idCounter}`;
  }

  private createBatches(
    jobId: string,
    files: UploadFileRecord[],
    transport: UploadTransport
  ): UploadBatchRecord[] {
    return buildUploadBatches(files, transport.capabilities).map((plan) => ({
      ...plan,
      id: this.makeId("upload-batch"),
      jobId,
      status: "pending",
      serverForwardsFiles: transport.capabilities.serverForwardsFiles,
      loadedBytes: 0,
    }));
  }

  private notify(): void {
    this.snapshot = { ...this.snapshot };
    this.listeners.forEach((listener) => listener());
  }

  enqueue(input: UploadEnqueueInput): void {
    const jobId = this.makeId("upload-job");
    const records: UploadFileRecord[] = input.files.map(
      ({ file, relativePath }) => ({
        id: this.makeId("upload-file"),
        jobId,
        file,
        name: file.name,
        size: file.size,
        relativePath: relativePath || file.name,
        context: input.context,
        status: "queued",
      })
    );
    if (records.length === 0) return;

    let failures: Record<
      string,
      { reasonKey: string; reasonParams?: Record<string, string | number> }
    > = {};
    try {
      const result = input.transport.validateFiles(
        records.map((record) => ({
          id: record.id,
          file: record.file,
          relativePath: record.relativePath,
        })),
        input.context
      );
      failures = Object.fromEntries(
        result.failures.map((failure) => [
          failure.fileId,
          {
            reasonKey: failure.reasonKey,
            reasonParams: failure.reasonParams,
          },
        ])
      );
    } catch {
      failures = Object.fromEntries(
        records.map((record) => [
          record.id,
          { reasonKey: "uploadCenter.validation.generic" },
        ])
      );
    }

    for (const record of records) {
      const failure = failures[record.id];
      if (failure) {
        record.status = "validation_failed";
        record.errorKey = failure.reasonKey;
        record.errorParams = failure.reasonParams;
        record.retryable = false;
      }
    }

    const validFiles = records.filter((record) => record.status === "queued");
    const batches = this.createBatches(jobId, validFiles, input.transport);

    const job: UploadJobRecord = {
      id: jobId,
      context: input.context,
      sourceLabel: input.sourceLabel,
      fileIds: records.map((record) => record.id),
      batchIds: batches.map((batch) => batch.id),
      status: batches.length > 0 ? "queued" : "completed",
    };

    const files = { ...this.snapshot.files };
    for (const record of records) files[record.id] = record;
    const jobs = { ...this.snapshot.jobs, [jobId]: job };
    const batchMap = { ...this.snapshot.batches };
    for (const batch of batches) batchMap[batch.id] = batch;

    this.snapshot = {
      files,
      fileOrder: [
        ...this.snapshot.fileOrder,
        ...records.map((record) => record.id),
      ],
      jobs,
      batches: batchMap,
      ...this.activeSamples(),
      cancelling: this.snapshot.cancelling,
    };
    this.transports.set(jobId, input.transport);
    if (input.onComplete) this.callbacks.set(jobId, input.onComplete);
    if (batches.length > 0) {
      this.queue.push(...batches.map((batch) => batch.id));
    } else {
      this.finalizeJob(jobId);
    }
    this.notify();
    void this.drain();
  }

  retryFailed(fileIds?: string[]): void {
    if (this.snapshot.cancelling) return;
    const only = fileIds ? new Set(fileIds) : null;
    const retryIdsByJob = new Map<string, string[]>();
    for (const [jobId, job] of Object.entries(this.snapshot.jobs)) {
      const retryIds = job.fileIds.filter((fileId) => {
        const file = this.snapshot.files[fileId];
        return (
          (!only || only.has(fileId)) &&
          (file?.status === "upload_failed" || file?.status === "cancelled") &&
          file.retryable !== false
        );
      });
      if (retryIds.length > 0) retryIdsByJob.set(jobId, retryIds);
    }
    if (retryIdsByJob.size === 0) return;

    const files = { ...this.snapshot.files };
    const jobs = { ...this.snapshot.jobs };
    const batches = { ...this.snapshot.batches };
    const newBatchIds: string[] = [];

    for (const [jobId, fileIds] of retryIdsByJob) {
      const job = jobs[jobId];
      const transport = this.transports.get(jobId);
      if (!job || !transport) continue;
      for (const fileId of fileIds) {
        files[fileId] = {
          ...files[fileId],
          status: "queued",
          error: undefined,
          errorKey: undefined,
          errorParams: undefined,
          retryable: undefined,
        };
      }
      const retryFiles = fileIds.map((fileId) => files[fileId]);
      const retryBatches = this.createBatches(jobId, retryFiles, transport);
      for (const batch of retryBatches) {
        batches[batch.id] = batch;
        newBatchIds.push(batch.id);
      }
      jobs[jobId] = {
        ...job,
        batchIds: [...job.batchIds, ...retryBatches.map((batch) => batch.id)],
        status: "queued",
      };
      this.completedCallbacks.delete(jobId);
    }

    this.snapshot = {
      ...this.snapshot,
      files,
      jobs,
      batches,
      ...this.activeSamples(),
    };
    this.queue.push(...newBatchIds);
    this.notify();
    void this.drain();
  }

  cancelAll(): boolean {
    // Once the browser has sent the body, aborting only discards the result.
    const sending = Array.from(this.controllers).filter(
      ([id, controller]) =>
        this.snapshot.batches[id].status === "uploading" &&
        !controller.signal.aborted
    );
    if (!this.queue.length && !sending.length) return false;

    const files = { ...this.snapshot.files };
    const batches = { ...this.snapshot.batches };
    for (const batchId of this.queue) {
      const batch = batches[batchId];
      batches[batchId] = { ...batch, status: "cancelled" };
      for (const id of batch.fileIds)
        files[id] = { ...files[id], ...CANCELLED_FILE };
    }
    this.queue = [];
    this.snapshot = {
      ...this.snapshot,
      files,
      batches,
      cancelling: sending.length > 0,
    };
    for (const [, controller] of sending) controller.abort();

    for (const jobId of Object.keys(this.snapshot.jobs)) {
      this.finalizeJob(jobId);
    }
    this.notify();
    return true;
  }

  close(): boolean {
    if (!this.canClose()) return false;
    this.snapshot = EMPTY_SNAPSHOT;
    this.queue = [];
    this.controllers.forEach((controller) => controller.abort());
    this.controllers.clear();
    this.transports.clear();
    this.callbacks.clear();
    this.completedCallbacks.clear();
    this.notify();
    return true;
  }

  /** Keep the session registry in sync with successful folder changes. */
  updateDirectory(
    knowledgeBaseId: string,
    oldPath: string,
    newPath?: string
  ): void {
    const paths = this.directories.get(knowledgeBaseId);
    if (!paths) return;
    for (const path of Array.from(paths)) {
      if (path !== oldPath && !path.startsWith(oldPath + "/")) continue;
      paths.delete(path);
      if (newPath) paths.add(newPath + path.slice(oldPath.length));
    }
  }

  private batchContext(
    job: UploadJobRecord,
    directory: string
  ): UploadBatchContext {
    const paths = this.directories.get(job.context.knowledgeBaseId);
    const base = (job.context.targetFolder || "/").replace(/\/+$/, "");
    let relativeRoot = directory;
    while (relativeRoot && !paths?.has(base + "/" + relativeRoot)) {
      relativeRoot = relativeRoot.slice(
        0,
        Math.max(0, relativeRoot.lastIndexOf("/"))
      );
    }
    return {
      directory,
      relativeRoot,
      mode: relativeRoot === directory ? "flat" : "create",
    };
  }

  private registerDirectory(job: UploadJobRecord, directory: string): void {
    const { knowledgeBaseId, targetFolder } = job.context;
    const paths = this.directories.get(knowledgeBaseId) ?? new Set<string>();
    let path = "";
    for (const part of [targetFolder, directory]
      .join("/")
      .split("/")
      .filter(Boolean)) {
      path += "/" + part;
      paths.add(path);
    }
    this.directories.set(knowledgeBaseId, paths);
  }

  private failPendingDirectoryBatches(
    jobId: string,
    directory: string,
    retryable: boolean
  ): void {
    const pending = this.queue
      .map((id) => this.snapshot.batches[id])
      .filter(
        (batch): batch is UploadBatchRecord =>
          Boolean(batch) &&
          batch.jobId === jobId &&
          (batch.directory === directory ||
            batch.directory?.startsWith(directory + "/") === true) &&
          batch.status === "pending"
      );
    if (pending.length === 0) return;
    const pendingIds = new Set(pending.map((batch) => batch.id));
    this.queue = this.queue.filter((id) => !pendingIds.has(id));
    for (const batch of pending) {
      this.updateFiles(batch.fileIds, {
        status: "upload_failed",
        error: undefined,
        errorKey: "uploadCenter.error.directoryRegistration",
        errorParams: undefined,
        retryable,
      });
      this.updateBatch(batch.id, { status: "failed" });
    }
  }

  private async drain(): Promise<void> {
    if (this.draining) return;
    this.draining = true;
    // XHR emits no upload progress while the server forwards the body.
    const timer = setInterval(() => this.notify(), 1000);
    try {
      // AIDP creates missing ancestors non-idempotently. Finish each batch
      // before deciding which path segments the next request should create.
      while (this.queue.length) {
        const batchId = this.queue.shift();
        if (batchId) await this.runBatch(batchId);
      }
    } finally {
      clearInterval(timer);
      this.draining = false;
    }
  }

  private async runBatch(batchId: string): Promise<void> {
    const batch = this.snapshot.batches[batchId];
    if (!batch || batch.status !== "pending") return;
    const job = this.snapshot.jobs[batch.jobId];
    const transport = this.transports.get(batch.jobId);
    if (!job || !transport) return;
    const context = this.batchContext(job, batch.directory ?? "");
    const { mode } = context;
    const controller = new AbortController();
    this.controllers.set(batchId, controller);
    this.updateBatch(batchId, {
      status: "uploading",
      startedAt: performance.now(),
      loadedBytes: 0,
    });
    this.updateFiles(batch.fileIds, { status: "uploading" });
    this.notify();

    const batchFiles: UploadBatchFile[] = batch.fileIds
      .map((fileId) => this.snapshot.files[fileId])
      .filter((file): file is UploadFileRecord => Boolean(file))
      .map((file) => ({
        id: file.id,
        file: file.file,
        relativePath: file.relativePath,
      }));

    try {
      const result = await transport.uploadBatch(
        batchFiles,
        job.context,
        context,
        controller.signal,
        (loaded, total) => this.updateBatchProgress(batchId, loaded, total)
      );
      this.applyBatchResult(batchId, result, mode);
    } catch (error) {
      const aborted =
        controller.signal.aborted ||
        (error instanceof DOMException && error.name === "AbortError");
      if (aborted) {
        this.applyCancelledBatch(batchId);
      } else {
        const reason =
          error instanceof Error && error.message
            ? error.message
            : "uploadCenter.error.unknown";
        this.applyBatchResult(
          batchId,
          {
            successFileIds: [],
            failed: batch.fileIds.map((fileId) => ({
              fileId,
              reason,
              retryable: true,
            })),
            requestFailed: true,
          },
          mode
        );
      }
    } finally {
      this.controllers.delete(batchId);
      if (this.snapshot.cancelling && this.controllers.size === 0) {
        this.snapshot = { ...this.snapshot, cancelling: false };
      }
      this.finalizeJob(batch.jobId);
      this.notify();
    }
  }

  private updateBatchProgress(
    batchId: string,
    loadedBytes: number,
    totalBytes: number
  ): void {
    const batch = this.snapshot.batches[batchId];
    if (batch?.status !== "uploading") return;
    const total = totalBytes > 0 ? totalBytes : batch.totalBytes;
    const loaded = Math.min(total, Math.max(batch.loadedBytes, loadedBytes));
    const now = performance.now();
    const finished = loaded === total;
    if (finished && loaded > 0 && batch.startedAt !== undefined) {
      const { sent } = this.snapshot;
      this.snapshot = {
        ...this.snapshot,
        sent: {
          bytes: (sent?.bytes ?? 0) + loaded,
          durationMs:
            (sent?.durationMs ?? 0) + Math.max(1, now - batch.startedAt),
        },
      };
    }
    this.updateBatch(batchId, {
      status: finished ? "processing" : "uploading",
      loadedBytes: loaded,
      totalBytes: total,
      processingStartedAt: finished ? now : undefined,
    });
    // Never throttle the transition to waiting for the server.
    if (
      finished ||
      now - this.lastProgressNotify >= PROGRESS_NOTIFY_INTERVAL_MS
    ) {
      this.lastProgressNotify = now;
      this.notify();
    }
  }

  private applyBatchResult(
    batchId: string,
    result: UploadBatchResult,
    mode: "create" | "flat"
  ): void {
    const batch = this.snapshot.batches[batchId];
    if (!batch) return;
    const success = new Set(result.successFileIds);
    const failed = new Map(
      result.failed.map((failure) => [failure.fileId, failure])
    );
    const updates: Record<string, Partial<UploadFileRecord>> = {};
    for (const fileId of batch.fileIds) {
      if (success.has(fileId)) {
        updates[fileId] = {
          status: "success",
          error: undefined,
          errorKey: undefined,
          errorParams: undefined,
          retryable: undefined,
        };
        continue;
      }
      const failure = failed.get(fileId);
      updates[fileId] = {
        status: "upload_failed",
        error: failure?.reason ?? "uploadCenter.error.unknown",
        errorKey: undefined,
        errorParams: undefined,
        retryable: failure?.retryable !== false,
      };
    }
    this.updateFiles(
      batch.fileIds,
      (fileId) => updates[fileId] ?? { status: "upload_failed" }
    );
    const succeeded = batch.fileIds.every((fileId) => success.has(fileId));
    if (
      succeeded &&
      batch.serverForwardsFiles &&
      batch.totalBytes > 0 &&
      batch.processingStartedAt !== undefined
    ) {
      const { forwarded } = this.snapshot;
      this.snapshot = {
        ...this.snapshot,
        forwarded: {
          bytes: (forwarded?.bytes ?? 0) + batch.totalBytes,
          durationMs:
            (forwarded?.durationMs ?? 0) +
            Math.max(1, performance.now() - batch.processingStartedAt),
        },
      };
    }
    this.updateBatch(batchId, {
      status: succeeded ? "success" : "failed",
      loadedBytes: batch.totalBytes,
    });
    const directory = batch.directory ?? "";
    if (mode === "create" && directory) {
      if (result.requestFailed) {
        const retryable = result.failed[0]?.retryable !== false;
        this.failPendingDirectoryBatches(batch.jobId, directory, retryable);
      } else {
        // A 200 response registers the directory even when some files failed.
        this.registerDirectory(this.snapshot.jobs[batch.jobId], directory);
      }
    }
  }

  private applyCancelledBatch(batchId: string): void {
    const batch = this.snapshot.batches[batchId];
    if (!batch) return;
    this.updateFiles(batch.fileIds, CANCELLED_FILE);
    this.updateBatch(batchId, { status: "cancelled" });
  }

  private finalizeJob(jobId: string): void {
    const job = this.snapshot.jobs[jobId];
    if (!job) return;
    const active = job.fileIds.some((id) => {
      const { status } = this.snapshot.files[id];
      return status === "queued" || status === "uploading";
    });
    const status = active ? "uploading" : "completed";
    if (job.status !== status) {
      this.snapshot = {
        ...this.snapshot,
        jobs: {
          ...this.snapshot.jobs,
          [jobId]: { ...job, status },
        },
      };
    }
    if (status === "completed" && !this.completedCallbacks.has(jobId)) {
      this.completedCallbacks.add(jobId);
      this.callbacks.get(jobId)?.();
    }
  }

  private updateFiles(
    fileIds: string[],
    update:
      | Partial<UploadFileRecord>
      | ((fileId: string) => Partial<UploadFileRecord>)
  ): void {
    const files = { ...this.snapshot.files };
    for (const fileId of fileIds) {
      const file = files[fileId];
      if (!file) continue;
      const patch = typeof update === "function" ? update(fileId) : update;
      files[fileId] = { ...file, ...patch };
    }
    this.snapshot = { ...this.snapshot, files };
  }

  private updateBatch(
    batchId: string,
    update: Partial<UploadBatchRecord>
  ): void {
    const batch = this.snapshot.batches[batchId];
    if (!batch) return;
    const next = { ...batch, ...update };
    this.snapshot = {
      ...this.snapshot,
      batches: { ...this.snapshot.batches, [batchId]: next },
    };
  }
}

export const createUploadCenterStore = (): UploadCenterStore =>
  new UploadCenterStore();
