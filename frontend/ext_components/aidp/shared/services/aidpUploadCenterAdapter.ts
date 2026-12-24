// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  AIDP_ALLOWED_EXTENSIONS,
  AIDP_SMALL_FILE_EXTENSIONS,
  AIDP_SMALL_FILE_MAX_SIZE_BYTES,
  AIDP_OTHER_FILE_MAX_SIZE_BYTES,
} from "@/ext_components/aidp/features/file-import/uploadConstants";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import { getAidpUploadErrorMessage } from "@/ext_components/aidp/shared/services/aidpUploadUtils";
import { isAidpNameConflictError } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import { joinFolderPath } from "@/ext_components/aidp/pages/knowledge-files/utils/aidpFolderUtils";
import type { AidpUploadFailedItem } from "@/ext_components/aidp/shared/types/management";
import type {
  UploadBatchContext,
  UploadBatchFile,
  UploadBatchResult,
  UploadCapabilities,
  UploadContext,
  UploadFileInput,
  UploadTransport,
  UploadValidationFailure,
  UploadValidationResult,
} from "@/types/uploadCenter";

export const AIDP_UPLOAD_CAPABILITIES: UploadCapabilities = {
  serverForwardsFiles: true,
  supportsTargetFolder: true,
  supportsRelativePaths: true,
  maxFilesPerBatch: 50,
  maxBytesPerBatch: 512 * 1024 * 1024,
  maxFilesTotal: 1000,
  maxBytesTotal: 10 * 1024 * 1024 * 1024,
};

const failure = (
  fileId: string,
  reasonKey: string,
  reasonParams?: Record<string, string | number>
): UploadValidationFailure => ({ fileId, reasonKey, reasonParams });

const extensionOf = (name: string): string =>
  name.toLowerCase().split(".").pop() ?? "";

const maxBytesFor = (file: File): number =>
  (AIDP_SMALL_FILE_EXTENSIONS as readonly string[]).includes(
    extensionOf(file.name)
  )
    ? AIDP_SMALL_FILE_MAX_SIZE_BYTES
    : AIDP_OTHER_FILE_MAX_SIZE_BYTES;

// Keep the first occurrence of each name and retain files that fit the
// selection, including smaller files added after a rejected large file.
export const selectAidpUploadFiles = <T extends UploadFileInput>(
  files: T[]
) => {
  const { maxFilesTotal, maxBytesTotal } = AIDP_UPLOAD_CAPABILITIES;
  const accepted: T[] = [];
  const duplicates: T[] = [];
  const overCount: T[] = [];
  const overSize: T[] = [];
  const names = new Set<string>();
  let bytes = 0;
  for (const item of files) {
    const { name, size } = item.file;
    if (names.has(name)) duplicates.push(item);
    else if (accepted.length >= maxFilesTotal) overCount.push(item);
    else if (bytes + size > maxBytesTotal) overSize.push(item);
    else {
      names.add(name);
      bytes += size;
      accepted.push(item);
    }
  }
  return { accepted, duplicates, overCount, overSize };
};

const validateFiles = (files: UploadBatchFile[]): UploadValidationResult => {
  const { accepted, duplicates, overCount, overSize } =
    selectAidpUploadFiles(files);
  const failures = [
    ...duplicates.map(({ id, file }) =>
      failure(id, "uploadCenter.validation.duplicateFile", {
        fileName: file.name,
      })
    ),
    ...overCount.map(({ id }) =>
      failure(id, "uploadCenter.validation.tooManyFiles", {
        max: AIDP_UPLOAD_CAPABILITIES.maxFilesTotal,
      })
    ),
    ...overSize.map(({ id }) =>
      failure(id, "uploadCenter.validation.tooManyBytes", {
        max: AIDP_UPLOAD_CAPABILITIES.maxBytesTotal / 1024 ** 3,
      })
    ),
  ];
  for (const file of accepted) {
    const extension = extensionOf(file.file.name);
    if (!(AIDP_ALLOWED_EXTENSIONS as readonly string[]).includes(extension)) {
      failures.push(
        failure(file.id, "uploadCenter.validation.invalidType", {
          fileName: file.file.name,
        })
      );
      continue;
    }
    const maxBytes = maxBytesFor(file.file);
    if (file.file.size > maxBytes) {
      failures.push(
        failure(file.id, "uploadCenter.validation.fileTooLarge", {
          fileName: file.file.name,
          maxSize: maxBytes / (1024 * 1024),
        })
      );
    }
  }
  return { failures };
};

const reasonForFailure = (
  item: AidpUploadFailedItem | undefined,
  language?: string
): string => {
  if (!item) return "uploadCenter.error.unknown";
  return language?.startsWith("zh")
    ? item.reason_zh || item.reason_en || "uploadCenter.error.unknown"
    : item.reason_en || item.reason_zh || "uploadCenter.error.unknown";
};

const uploadBatch = async (
  files: UploadBatchFile[],
  context: UploadContext,
  batch: UploadBatchContext,
  signal: AbortSignal,
  onProgress: (loaded: number, total: number) => void
): Promise<UploadBatchResult> => {
  const byName = new Map(files.map((file) => [file.file.name, file.id]));
  const nonRetryableReason = (reason: string): boolean =>
    /已存在|already exists|启动入库失败|Failed to initiate file ingestion/i.test(
      reason
    );
  // An explicit "/" targets the POC root. Flat uploads omit both directory fields.
  let folder;
  if (context.targetFolder) {
    const suffix = batch.directory
      .slice(batch.relativeRoot.length)
      .replace(/^\//, "");
    folder = {
      targetFolder: joinFolderPath(context.targetFolder, batch.relativeRoot),
      relativePaths: files.map(({ file }) =>
        suffix ? suffix + "/" + file.name : file.name
      ),
    };
  }
  let response;
  try {
    response = await aidpKnowledgeService.uploadDocsWithProgress(
      context.knowledgeBaseId,
      files.map((file) => file.file),
      onProgress,
      signal,
      folder
    );
  } catch (error) {
    if (signal.aborted) throw error;
    const reason = getAidpUploadErrorMessage(
      error,
      context.translate ?? ((key) => key),
      "uploadCenter.error.unknown"
    );
    const retryable = !isAidpNameConflictError(error);
    return {
      successFileIds: [],
      failed: files.map((file) => ({
        fileId: file.id,
        reason,
        retryable,
      })),
      requestFailed: true,
    };
  }

  const successFileIds: string[] = [];
  const failed: UploadBatchResult["failed"] = [];
  const handled = new Set<string>();

  for (const item of response.success_list ?? []) {
    const fileId = item.file_name && byName.get(item.file_name);
    if (fileId) {
      successFileIds.push(fileId);
      handled.add(fileId);
    }
  }
  for (const item of response.failed_list ?? []) {
    const fileId = item.file_name && byName.get(item.file_name);
    if (!fileId) continue;
    const reason = reasonForFailure(item, context.language);
    failed.push({
      fileId,
      reason,
      retryable:
        String(item.code ?? "") !== "1089" && !nonRetryableReason(reason),
    });
    handled.add(fileId);
  }
  for (const file of files) {
    if (handled.has(file.id)) continue;
    failed.push({
      fileId: file.id,
      reason: "uploadCenter.error.unknown",
      retryable: true,
    });
  }

  return { successFileIds, failed };
};

export const aidpUploadTransport: UploadTransport = {
  capabilities: AIDP_UPLOAD_CAPABILITIES,
  validateFiles,
  uploadBatch,
};

export const aidpFlatUploadTransport: UploadTransport = {
  ...aidpUploadTransport,
  capabilities: {
    ...AIDP_UPLOAD_CAPABILITIES,
    supportsTargetFolder: false,
    supportsRelativePaths: false,
  },
};
