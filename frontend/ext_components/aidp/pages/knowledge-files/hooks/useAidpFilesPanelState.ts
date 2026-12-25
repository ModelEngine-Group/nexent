// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";
import { App } from "antd";

import type {
  AidpDocumentItem,
  AidpFolderFileItem,
} from "@/ext_components/aidp/shared/types/management";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import { useAidpChunkMetadata } from "@/ext_components/aidp/pages/knowledge-files/hooks/useAidpChunkMetadata";
import { useAidpFolderTree } from "@/ext_components/aidp/pages/knowledge-files/hooks/useAidpFolderTree";
import { useAidpFlatFiles } from "@/ext_components/aidp/pages/knowledge-files/hooks/useAidpFlatFiles";
import type { AidpFolderNodeTarget } from "@/ext_components/aidp/pages/knowledge-files/components/AidpFolderTree";
import {
  AIDP_DETAIL_PAGE_SIZE,
  folderTreeStatusMeta,
} from "@/ext_components/aidp/pages/knowledge-files/utils/aidpKnowledgeDetailUtils";
import { joinFolderPath } from "@/ext_components/aidp/pages/knowledge-files/utils/aidpFolderUtils";
import type { AidpDroppedFile } from "@/ext_components/aidp/pages/knowledge-files/utils/aidpDropFiles";
import type {
  AidpKnowledgeFilesPanelProps,
  FileDeleteFailure,
  FileMoveFailure,
  FileMoveRequest,
  FileTablePage,
  FileTableRecord,
  FolderNameDialog,
  FolderTableRow,
  FileTableRow,
} from "../components/AidpKnowledgeFilesPanel.types";

const EMPTY_PAGE: FileTablePage = {
  folders: [],
  files: [],
  total: 0,
  totalReliable: true,
};

type StateProps = Pick<
  AidpKnowledgeFilesPanelProps,
  | "knowledgeBase"
  | "withFolders"
  | "onFolderChange"
  | "initialPath"
  | "pollingPaused"
  | "onFilesChanged"
>;

export const useAidpFilesPanelState = ({
  knowledgeBase,
  withFolders,
  onFolderChange,
  initialPath = "/",
  pollingPaused = false,
  onFilesChanged,
}: StateProps) => {
  const { t, i18n } = useTranslation();
  const { message, modal } = App.useApp();
  const queryClient = useQueryClient();
  const scope = useAidpQueryScope();

  const [currentPath, setPath] = useState(initialPath);
  // Top box = full-tree search; table header search = current folder.
  const [globalKeywordInput, setGlobalKeywordInput] = useState("");
  const [globalKeyword, setGlobalKeyword] = useState("");
  const [folderKeywordInput, setFolderKeywordInput] = useState("");
  const [folderKeyword, setFolderKeyword] = useState("");
  const [folderSearchOpen, setFolderSearchOpen] = useState(false);
  const [pageParams, setPageParams] = useState({
    page: 1,
    pageSize: AIDP_DETAIL_PAGE_SIZE,
  });
  const [searchPageParams, setSearchPageParams] = useState({
    page: 1,
    pageSize: AIDP_DETAIL_PAGE_SIZE,
  });
  const [selectedFileKeys, setSelectedFileKeys] = useState<React.Key[]>([]);
  const [columnWidths, setColumnWidths] = useState<Record<string, number>>({});
  const [treeReloadToken, setTreeReloadToken] = useState(0);
  const [importState, setImportState] = useState<{
    open: boolean;
    target: string;
    files: AidpDroppedFile[];
    readingDropped: boolean;
  }>({ open: false, target: "/", files: [], readingDropped: false });
  const [folderNameDialog, setFolderNameDialog] =
    useState<FolderNameDialog | null>(null);
  const [folderNameSaving, setFolderNameSaving] = useState(false);
  const [folderNameError, setFolderNameError] = useState<string | null>(null);
  const [folderMoveTarget, setFolderMoveTarget] =
    useState<AidpFolderNodeTarget | null>(null);
  const [fileMoveRequest, setFileMoveRequest] =
    useState<FileMoveRequest | null>(null);
  const [fileRenameTarget, setFileRenameTarget] =
    useState<AidpFolderFileItem | null>(null);
  const [fileRenameSaving, setFileRenameSaving] = useState(false);
  const [retryingFileUuid, setRetryingFileUuid] = useState<string | null>(null);
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  // Whole-file metadata editing through the batch-metadata file_uuid_list
  // variant; only offered while the KB is bound to an ontology domain.
  const [metadataFile, setMetadataFile] = useState<AidpDocumentItem | null>(
    null
  );
  const [batchMetadataFiles, setBatchMetadataFiles] = useState<
    AidpDocumentItem[] | null
  >(null);
  const [metadataDeleteFiles, setMetadataDeleteFiles] = useState<
    AidpDocumentItem[] | null
  >(null);
  const [tagEditFiles, setTagEditFiles] = useState<AidpDocumentItem[] | null>(
    null
  );
  const { odId, metadataFields, retryMetadata } = useAidpChunkMetadata({
    id: knowledgeBase.bind_lib_id,
    type: knowledgeBase.bind_lib_type,
  });
  const [moveFailures, setMoveFailures] = useState<FileMoveFailure | null>(
    null
  );
  const [deleteFailures, setDeleteFailures] =
    useState<FileDeleteFailure | null>(null);
  const [movingFileUuids, setMovingFileUuids] = useState<string[]>([]);
  const [dragOverFolderKey, setDragOverFolderKey] = useState<string | null>(
    null
  );
  const [breadcrumbDropPath, setBreadcrumbDropPath] = useState<string | null>(
    null
  );

  const dialogOpen =
    importState.open ||
    folderNameDialog !== null ||
    folderMoveTarget !== null ||
    fileMoveRequest !== null ||
    fileRenameTarget !== null ||
    deleteConfirmOpen ||
    metadataFile !== null ||
    batchMetadataFiles !== null ||
    metadataDeleteFiles !== null ||
    tagEditFiles !== null;

  // Keep the knowledge-base URL in sync with the current folder so browser
  // back from a file detail returns to the same folder instead of the root.
  useEffect(() => {
    if (currentPath === initialPath) return;
    onFolderChange(currentPath);
  }, [currentPath, initialPath, onFolderChange]);

  // Global search uses the flat API even on a deployment with folders.
  const flatListActive = !withFolders || globalKeyword.length > 0;
  const activePage = flatListActive ? searchPageParams : pageParams;
  const setActivePage = flatListActive ? setSearchPageParams : setPageParams;
  const treeQuery = useAidpFolderTree(
    knowledgeBase.kds_id,
    currentPath,
    pageParams.page,
    pageParams.pageSize,
    folderKeyword,
    !flatListActive,
    pollingPaused || dialogOpen
  );
  const flatQuery = useAidpFlatFiles(
    knowledgeBase.kds_id,
    searchPageParams.page,
    searchPageParams.pageSize,
    globalKeyword,
    flatListActive,
    pollingPaused || dialogOpen
  );
  const activeQuery = flatListActive ? flatQuery : treeQuery;
  const {
    folders,
    files: displayedFiles,
    total: displayedTotal,
    totalReliable,
    hasMore = false,
  } = activeQuery.data ?? EMPTY_PAGE;
  const displayedLoading = activeQuery.isFetching;
  const displayedError = activeQuery.isError
    ? getAidpErrorMessage(
        activeQuery.error,
        t,
        t("aidpKnowledge.detailFilesLoadFailed")
      )
    : undefined;

  // Commit each filter and its first page together to avoid fetching the old
  // page with the new keyword.
  useEffect(() => {
    const next = globalKeywordInput.trim();
    if (next === globalKeyword) return;
    const timer = window.setTimeout(() => {
      setGlobalKeyword(next);
      setSearchPageParams((current) => ({ ...current, page: 1 }));
      if (next) {
        setFolderKeywordInput("");
        setFolderKeyword("");
        setFolderSearchOpen(false);
        if (folderKeyword)
          setPageParams((current) => ({ ...current, page: 1 }));
      }
    }, 300);
    return () => window.clearTimeout(timer);
  }, [globalKeywordInput, globalKeyword, folderKeyword]);

  useEffect(() => {
    const next = folderKeywordInput.trim();
    if (next === folderKeyword) return;
    const timer = window.setTimeout(() => {
      setFolderKeyword(next);
      setPageParams((current) => ({ ...current, page: 1 }));
    }, 300);
    return () => window.clearTimeout(timer);
  }, [folderKeywordInput, folderKeyword]);

  useEffect(() => {
    if (!activeQuery.isSuccess || displayedLoading || !totalReliable) return;
    const lastPage = Math.max(
      1,
      Math.ceil(displayedTotal / activePage.pageSize)
    );
    if (activePage.page > lastPage) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- The server total can shrink after a refresh.
      setActivePage({ page: lastPage, pageSize: activePage.pageSize });
    }
  }, [
    activeQuery.isSuccess,
    displayedLoading,
    totalReliable,
    displayedTotal,
    activePage,
    setActivePage,
  ]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- Selections and move failures belong to one page.
    setSelectedFileKeys([]);
    setMoveFailures(null);
  }, [
    currentPath,
    globalKeyword,
    folderKeyword,
    activePage.page,
    activePage.pageSize,
  ]);

  const refreshAll = useCallback(() => {
    setTreeReloadToken((current) => current + 1);
    void queryClient.invalidateQueries({
      queryKey: [...scope.key, "folder-tree", knowledgeBase.kds_id],
    });
    void queryClient.invalidateQueries({
      queryKey: [...scope.key, "ingested-file-search", knowledgeBase.kds_id],
    });
    onFilesChanged?.();
  }, [knowledgeBase.kds_id, onFilesChanged, queryClient, scope.key]);

  const setCurrentPath = useCallback((path: string) => {
    setPath(path);
    setPageParams((current) => ({ ...current, page: 1 }));
  }, []);

  const openFolder = useCallback(
    (path: string) => {
      setCurrentPath(path);
      setGlobalKeyword("");
      setGlobalKeywordInput("");
      setFolderKeyword("");
      setFolderKeywordInput("");
      setFolderSearchOpen(false);
      setSearchPageParams((current) => ({ ...current, page: 1 }));
    },
    [setCurrentPath]
  );

  const openImport = useCallback(
    (target: string, droppedFiles: AidpDroppedFile[] = []) => {
      setImportState({
        open: true,
        target,
        files: droppedFiles,
        readingDropped: false,
      });
    },
    []
  );

  const beginDroppedImport = useCallback((target: string) => {
    setImportState((current) =>
      current.open && current.target === target
        ? { ...current, readingDropped: true }
        : { open: true, target, files: [], readingDropped: true }
    );
  }, []);

  const appendDroppedImportFiles = useCallback(
    (target: string, droppedFiles: AidpDroppedFile[]) => {
      if (!droppedFiles.length) return;
      setImportState((current) =>
        current.open && current.target === target
          ? { ...current, files: [...current.files, ...droppedFiles] }
          : current
      );
    },
    []
  );

  const finishDroppedImport = useCallback((target: string) => {
    setImportState((current) =>
      current.open && current.target === target
        ? { ...current, readingDropped: false }
        : current
    );
  }, []);

  const rows = useMemo<FileTableRecord[]>(() => {
    const folderRows: FolderTableRow[] =
      activePage.page === 1 && !folderKeyword.trim()
        ? folders.map((folder) => {
            const path = joinFolderPath(currentPath, folder.folder_name);
            return {
              key: `folder:${path}`,
              kind: "folder",
              name: folder.folder_name,
              path,
            };
          })
        : [];
    const fileRows: FileTableRow[] = displayedFiles.map((file, index) => ({
      key: `file:${file.file_uuid || `${index}:${file.file_name || ""}`}`,
      kind: "file",
      name: file.file_name || "",
      file,
    }));
    return [...folderRows, ...fileRows];
  }, [currentPath, displayedFiles, folders, folderKeyword, activePage.page]);

  const hasContent = rows.length > 0;
  const showEmptyState =
    !displayedLoading &&
    !displayedError &&
    !hasContent &&
    activePage.page === 1 &&
    activeQuery.isSuccess;

  const fileNameByUuid = useMemo(
    () =>
      new Map(
        displayedFiles
          .filter((file) => file.file_uuid)
          .map((file) => [file.file_uuid as string, file.file_name || ""])
      ),
    [displayedFiles]
  );

  const permissionsForFile = useCallback(
    (file: AidpFolderFileItem) => {
      const permissions = folderTreeStatusMeta(file.status)?.permissions;
      if (!permissions) return null;
      return withFolders
        ? permissions
        : {
            ...permissions,
            canRename: false,
            canMove: false,
            canDownload: true,
          };
    },
    [withFolders]
  );

  const selection = useMemo(() => {
    const keys = new Set(selectedFileKeys);
    const selectedFileItems: AidpFolderFileItem[] = [];
    const selectedFileUuids: string[] = [];
    const selectedDeletableUuids: string[] = [];
    const selectedMovableUuids: string[] = [];
    let canEditSelectedMetadata = true;
    for (const file of displayedFiles) {
      const uuid = file.file_uuid;
      if (!uuid || !keys.has(`file:${uuid}`)) continue;
      const permissions = permissionsForFile(file);
      selectedFileItems.push(file);
      selectedFileUuids.push(uuid);
      if (permissions?.canDelete) selectedDeletableUuids.push(uuid);
      if (permissions?.canMove) selectedMovableUuids.push(uuid);
      if (!permissions?.canEditMetadata) canEditSelectedMetadata = false;
    }
    return {
      selectedFileItems,
      selectedFileUuids,
      selectedDeletableUuids,
      selectedMovableUuids,
      canEditSelectedMetadata:
        canEditSelectedMetadata && selectedFileItems.length === keys.size,
    };
  }, [displayedFiles, selectedFileKeys, permissionsForFile]);

  return {
    t,
    i18n,
    message,
    modal,
    currentPath,
    setCurrentPath,
    globalKeywordInput,
    setGlobalKeywordInput,
    globalKeyword,
    folderKeywordInput,
    setFolderKeywordInput,
    folderKeyword,
    folderSearchOpen,
    setFolderSearchOpen,
    activePage,
    setActivePage,
    totalReliable,
    hasMore,
    selectedFileKeys,
    setSelectedFileKeys,
    columnWidths,
    setColumnWidths,
    treeReloadToken,
    importState,
    setImportState,
    folderNameDialog,
    setFolderNameDialog,
    folderNameSaving,
    setFolderNameSaving,
    folderNameError,
    setFolderNameError,
    folderMoveTarget,
    setFolderMoveTarget,
    fileMoveRequest,
    setFileMoveRequest,
    fileRenameTarget,
    setFileRenameTarget,
    fileRenameSaving,
    setFileRenameSaving,
    retryingFileUuid,
    setRetryingFileUuid,
    deleteConfirmOpen,
    setDeleteConfirmOpen,
    metadataFile,
    setMetadataFile,
    batchMetadataFiles,
    setBatchMetadataFiles,
    metadataDeleteFiles,
    setMetadataDeleteFiles,
    tagEditFiles,
    setTagEditFiles,
    odId,
    metadataFields,
    retryMetadata,
    moveFailures,
    setMoveFailures,
    deleteFailures,
    setDeleteFailures,
    movingFileUuids,
    setMovingFileUuids,
    dragOverFolderKey,
    setDragOverFolderKey,
    breadcrumbDropPath,
    setBreadcrumbDropPath,
    dialogOpen,
    flatListActive,
    displayedFiles,
    displayedTotal,
    displayedLoading,
    displayedError,
    refreshAll,
    openFolder,
    openImport,
    beginDroppedImport,
    appendDroppedImportFiles,
    finishDroppedImport,
    rows,
    showEmptyState,
    fileNameByUuid,
    permissionsForFile,
    ...selection,
  };
};

export type AidpFilesPanelState = ReturnType<typeof useAidpFilesPanelState>;
