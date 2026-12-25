// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/**
 * Browser drag-and-drop only exposes a directory as `DataTransferItem`s. The
 * `File` list flattens every file to its base name, which would lose the
 * folder hierarchy the upload contract needs. This walks the entry tree and
 * returns each file with its path relative to the dropped root.
 */

export interface AidpDroppedFile {
  file: File;
  /** Path including the dropped folder name, e.g. `合同/2026/a.pdf`. */
  relativePath: string;
}

interface LegacyFileSystemEntry {
  isFile: boolean;
  isDirectory: boolean;
  name: string;
  file?: (
    success: (file: File) => void,
    error: (error: unknown) => void
  ) => void;
  createReader?: () => {
    readEntries: (
      success: (entries: LegacyFileSystemEntry[]) => void,
      error: (error: unknown) => void
    ) => void;
  };
}

const readDirectoryEntries = (
  reader: NonNullable<
    ReturnType<NonNullable<LegacyFileSystemEntry["createReader"]>>
  >
): Promise<LegacyFileSystemEntry[]> =>
  new Promise((resolve, reject) => {
    const collected: LegacyFileSystemEntry[] = [];
    const readBatch = () => {
      reader.readEntries((entries) => {
        if (entries.length === 0) {
          resolve(collected);
          return;
        }
        collected.push(...entries);
        readBatch();
      }, reject);
    };
    readBatch();
  });

const DROP_TRAVERSAL_CONCURRENCY = 8;

/** Map entries with a fixed worker count so a deep tree cannot flood the browser. */
const mapWithConcurrency = async <T, R>(
  items: T[],
  mapper: (item: T) => Promise<R>,
  limit = DROP_TRAVERSAL_CONCURRENCY
): Promise<R[]> => {
  const results = new Array<R>(items.length);
  let nextIndex = 0;
  const workers = Array.from(
    { length: Math.min(limit, items.length) },
    async () => {
      while (nextIndex < items.length) {
        const index = nextIndex;
        nextIndex += 1;
        results[index] = await mapper(items[index]);
      }
    }
  );
  await Promise.all(workers);
  return results;
};

const walkEntry = async (
  entry: LegacyFileSystemEntry,
  parentPath: string
): Promise<AidpDroppedFile[]> => {
  const entryPath = parentPath ? `${parentPath}/${entry.name}` : entry.name;
  if (entry.isFile && entry.file) {
    const file = await new Promise<File>((resolve, reject) =>
      entry.file!(resolve, reject)
    );
    return [{ file, relativePath: entryPath }];
  }
  if (entry.isDirectory && entry.createReader) {
    const reader = entry.createReader();
    const children = await readDirectoryEntries(reader);
    const nested = await mapWithConcurrency(children, (child) =>
      walkEntry(child, entryPath)
    );
    return nested.flat();
  }
  return [];
};

export interface DroppedFilesProgress {
  /** Called when the drop contains at least one file or readable folder. */
  onStart?: () => void;
  /** Files that are already available without waiting for directory traversal. */
  onInitialFiles?: (files: AidpDroppedFile[]) => void;
  /** Files discovered later while reading dropped folders. */
  onFiles?: (files: AidpDroppedFile[]) => void;
  /** Whether a directory traversal is still in progress. */
  onReadingChange?: (reading: boolean) => void;
  onFoldersSkipped?: (count: number) => void;
}

/** Collect dropped files, preserving subdirectories when the browser allows it. */
export const collectDroppedFiles = async (
  dataTransfer: DataTransfer,
  onFoldersSkipped?: (count: number) => void
): Promise<AidpDroppedFile[]> =>
  collectDroppedFilesProgressively(dataTransfer, { onFoldersSkipped });

/**
 * Collect dropped files while reporting immediately available files first.
 *
 * Top-level files can be handed over synchronously so the UI shows them as
 * soon as they are dropped; folders are traversed afterwards and delivered
 * through `onFiles` while `onReadingChange(true)` marks the wait.
 */
export const collectDroppedFilesProgressively = async (
  dataTransfer: DataTransfer,
  progress: DroppedFilesProgress = {}
): Promise<AidpDroppedFile[]> => {
  const items = Array.from(dataTransfer.items ?? []);
  const entries = items
    .map((item) => {
      const getAsEntry = (
        item as DataTransferItem & {
          webkitGetAsEntry?: () => LegacyFileSystemEntry | null;
        }
      ).webkitGetAsEntry;
      const entry =
        typeof getAsEntry === "function" ? getAsEntry.call(item) : null;
      return entry ? { item, entry } : null;
    })
    .filter(
      (
        pair
      ): pair is { item: DataTransferItem; entry: LegacyFileSystemEntry } =>
        Boolean(pair)
    );

  if (entries.length > 0) {
    // Skip top-level folders before opening a directory reader, including empty folders.
    const accepted = progress.onFoldersSkipped
      ? entries.filter(({ entry }) => !entry.isDirectory)
      : entries;
    if (accepted.length < entries.length)
      progress.onFoldersSkipped?.(entries.length - accepted.length);

    const immediate: AidpDroppedFile[] = [];
    const pending: LegacyFileSystemEntry[] = [];
    for (const { item, entry } of accepted) {
      const syncFile =
        entry.isFile && typeof item.getAsFile === "function"
          ? item.getAsFile()
          : null;
      if (syncFile) {
        immediate.push({ file: syncFile, relativePath: entry.name });
      } else {
        pending.push(entry);
      }
    }
    if (immediate.length || pending.length) progress.onStart?.();
    if (immediate.length) progress.onInitialFiles?.(immediate);
    if (pending.length === 0) {
      progress.onReadingChange?.(false);
      return immediate;
    }

    progress.onReadingChange?.(true);
    try {
      const rest = (
        await mapWithConcurrency(pending, (entry) => walkEntry(entry, ""))
      ).flat();
      if (rest.length) progress.onFiles?.(rest);
      return [...immediate, ...rest];
    } finally {
      progress.onReadingChange?.(false);
    }
  }

  const files = Array.from(dataTransfer.files ?? []).map((file) => ({
    file,
    relativePath: file.name,
  }));
  if (files.length) progress.onStart?.();
  if (files.length) progress.onInitialFiles?.(files);
  progress.onReadingChange?.(false);
  return files;
};

/** Read a folder-picker selection, which already carries `webkitRelativePath`. */
export const filesFromPicker = (files: FileList | File[]): AidpDroppedFile[] =>
  Array.from(files).map((file) => ({
    file,
    relativePath: file.webkitRelativePath || file.name,
  }));
