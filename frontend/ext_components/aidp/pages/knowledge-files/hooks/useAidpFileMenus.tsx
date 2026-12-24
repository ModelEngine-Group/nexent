// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useCallback } from "react";
import { useMutation } from "@tanstack/react-query";
import { Button, Dropdown, Tooltip } from "antd";
import type { MenuProps } from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  DeleteOutlined,
  DownloadOutlined,
  EditOutlined,
  FileTextOutlined,
  FolderOpenOutlined,
  FolderOutlined,
  MoreOutlined,
  TagsOutlined,
  ReloadOutlined,
} from "@ant-design/icons";

import AidpOverflowText from "@/ext_components/aidp/shared/components/AidpOverflowText";
import type {
  AidpDocumentItem,
  AidpFolderFileItem,
} from "@/ext_components/aidp/shared/types/management";
import type { AidpFolderNodeTarget } from "@/ext_components/aidp/pages/knowledge-files/components/AidpFolderTree";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import {
  formatDetailDateTime,
  formatFileSize,
  folderTreeStatusMeta,
  splitFileNameExtension,
  withResizableHeaders,
} from "@/ext_components/aidp/pages/knowledge-files/utils/aidpKnowledgeDetailUtils";
import log from "@/lib/logger";
import { hasAidpFileMoveDrag } from "@/ext_components/aidp/pages/knowledge-files/utils/aidpFileDrag";
import { folderPathSegments } from "@/ext_components/aidp/pages/knowledge-files/utils/aidpFolderUtils";
import {
  FILE_COLUMN_MIN_WIDTHS,
  localizedFailureReason,
  toDocumentItem,
  type AidpKnowledgeFilesPanelProps,
  type FileTableRecord,
  type FolderTableRow,
} from "../components/AidpKnowledgeFilesPanel.types";
import type { AidpFilesPanelState } from "./useAidpFilesPanelState";
import type { AidpFileActions } from "./useAidpFileActions";

export const useAidpFileMenus = (
  state: AidpFilesPanelState,
  actions: AidpFileActions,
  knowledgeBase: AidpKnowledgeFilesPanelProps["knowledgeBase"],
  canEdit: boolean,
  onOpenFile: AidpKnowledgeFilesPanelProps["onOpenFile"]
) => {
  const {
    t,
    i18n,
    message,
    currentPath,
    columnWidths,
    setColumnWidths,
    setFolderNameDialog,
    setFolderMoveTarget,
    setFileMoveRequest,
    fileRenameTarget,
    setFileRenameTarget,
    retryingFileUuid,
    setRetryingFileUuid,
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
    breadcrumbDropPath,
    setBreadcrumbDropPath,
    refreshAll,
    openFolder,
    permissionsForFile,
  } = state;
  const {
    handleInternalMoveDrop,
    handleDownload,
    handleDeleteFile,
    handleDeleteFolder,
  } = actions;

  const { mutateAsync: retryUpload } = useMutation({
    mutationFn: ({
      fileUuid,
      onlyRetryGraph,
    }: {
      fileUuid: string;
      onlyRetryGraph: boolean;
    }) =>
      aidpKnowledgeService.retryUploadTasks(knowledgeBase.kds_id, [
        { file_uuid: fileUuid, only_retry_graph: onlyRetryGraph },
      ]),
  });
  const { mutateAsync: saveMetadata, isPending: metadataSubmitting } =
    useMutation({
      mutationFn: (
        payload: Parameters<
          typeof aidpKnowledgeService.batchUpdateChunkMetadata
        >[1]
      ) =>
        aidpKnowledgeService.batchUpdateChunkMetadata(
          knowledgeBase.kds_id,
          payload
        ),
    });

  const folderMenuItems = useCallback((): NonNullable<MenuProps["items"]> => {
    if (!canEdit) return [];
    return [
      {
        key: "create",
        icon: <FolderOpenOutlined />,
        label: t("aidpKnowledge.folderCreate"),
      },
      {
        key: "rename",
        icon: <EditOutlined />,
        label: t("aidpKnowledge.folderRename"),
      },
      {
        key: "move",
        icon: <FolderOpenOutlined />,
        label: t("aidpKnowledge.folderMove"),
      },
      {
        key: "delete",
        icon: <DeleteOutlined />,
        label: t("aidpKnowledge.folderDelete"),
      },
    ];
  }, [canEdit, t]);

  const handleFolderMenuClick = useCallback(
    (row: FolderTableRow, key: string) => {
      const target: AidpFolderNodeTarget = {
        path: row.path,
        name: row.name,
      };
      if (key === "create")
        setFolderNameDialog({ mode: "create", parentPath: row.path });
      if (key === "rename") setFolderNameDialog({ mode: "rename", target });
      if (key === "move") setFolderMoveTarget(target);
      if (key === "delete") handleDeleteFolder(target);
    },
    [handleDeleteFolder, setFolderMoveTarget, setFolderNameDialog]
  );

  const handleRetryFile = useCallback(
    async (file: AidpFolderFileItem) => {
      if (!file.file_uuid) return;
      setRetryingFileUuid(file.file_uuid);
      const onlyRetryGraph = folderTreeStatusMeta(file.status)?.code === 5;
      try {
        const result = await retryUpload({
          fileUuid: file.file_uuid,
          onlyRetryGraph,
        });
        if (result.summary.failed > 0) {
          const first = result.failed_list[0];
          const reason = localizedFailureReason(
            first,
            i18n.language,
            t("aidpKnowledge.retryTaskFailed")
          );
          throw new Error(reason);
        }
        message.success(t("aidpKnowledge.retryTaskSuccess"));
        refreshAll();
      } catch (error) {
        log.error("Failed to retry AIDP file:", {
          id: knowledgeBase.kds_id,
          fileUuid: file.file_uuid,
          error,
        });
        message.error(
          getAidpErrorMessage(error, t, t("aidpKnowledge.retryTaskFailed"))
        );
      } finally {
        setRetryingFileUuid(null);
      }
    },
    [
      i18n.language,
      knowledgeBase.kds_id,
      message,
      refreshAll,
      retryUpload,
      setRetryingFileUuid,
      t,
    ]
  );

  const fileMenuItems = useCallback(
    (file: AidpFolderFileItem): NonNullable<MenuProps["items"]> => {
      if (!canEdit) return [];
      const permissions = permissionsForFile(file);
      const items: NonNullable<MenuProps["items"]> = [];
      if (odId !== null && file.file_uuid && permissions?.canEditMetadata) {
        items.push(
          {
            key: "metadata-add",
            icon: <TagsOutlined />,
            label: t("aidpKnowledge.batchMetadataTitle"),
            disabled: metadataFields.length === 0,
          },
          {
            key: "metadata-delete",
            icon: <TagsOutlined />,
            label: t("aidpKnowledge.batchMetadataDeleteTitle"),
            disabled: metadataFields.length === 0,
          },
          {
            key: "metadata-tag",
            icon: <TagsOutlined />,
            label: t("aidpKnowledge.batchTagsTitle"),
          }
        );
      }
      const metadataActionCount = items.length;
      if (permissions?.canMove) {
        items.push({
          key: "move",
          icon: <FolderOpenOutlined />,
          label: t("aidpKnowledge.fileMove"),
        });
      }
      if (permissions?.canRename) {
        items.push({
          key: "rename",
          icon: <EditOutlined />,
          label: t("aidpKnowledge.fileRename"),
        });
      }
      if (permissions?.canRetry) {
        items.push({
          key: "retry",
          icon: <ReloadOutlined spin={retryingFileUuid === file.file_uuid} />,
          label: t("aidpKnowledge.retryTask"),
        });
      }
      if (metadataActionCount > 0 && items.length > metadataActionCount) {
        items.splice(metadataActionCount, 0, { type: "divider" as const });
      }
      return items;
    },
    [
      canEdit,
      metadataFields.length,
      odId,
      permissionsForFile,
      retryingFileUuid,
      t,
    ]
  );

  const handleFileMenuClick = useCallback(
    (file: AidpFolderFileItem, key: string) => {
      if (key === "metadata-add") {
        setMetadataFile(toDocumentItem(file));
      }
      if (key === "metadata-delete") {
        setMetadataDeleteFiles([toDocumentItem(file)]);
      }
      if (key === "metadata-tag") {
        setTagEditFiles([toDocumentItem(file)]);
      }
      if (key === "move" && file.file_uuid) {
        setFileMoveRequest({
          fileUuids: [file.file_uuid],
          title: t("aidpKnowledge.fileMoveTitle", {
            name: file.file_name || "",
          }),
        });
      }
      if (key === "rename") setFileRenameTarget(file);
      if (key === "retry") void handleRetryFile(file);
    },
    [
      handleRetryFile,
      setMetadataDeleteFiles,
      setMetadataFile,
      setTagEditFiles,
      setFileMoveRequest,
      setFileRenameTarget,
      t,
    ]
  );

  const baseColumns: ColumnsType<FileTableRecord> = [
    {
      title: t("aidpKnowledge.detailFileName"),
      key: "file_name",
      fixed: "left",
      width: 230,
      ellipsis: { showTitle: false },
      render: (_value, record) =>
        record.kind === "folder" ? (
          <button
            type="button"
            className="flex max-w-full items-center gap-2 truncate text-left text-blue-600 hover:text-blue-700 hover:underline"
            onClick={() => openFolder(record.path)}
          >
            <FolderOutlined className="shrink-0 text-[#1677ff]" />
            <AidpOverflowText>{record.name}</AidpOverflowText>
          </button>
        ) : (
          <button
            type="button"
            disabled={
              !record.file.file_uuid ||
              !permissionsForFile(record.file)?.canPreview
            }
            data-aidp-file-name="true"
            className="flex max-w-full items-center gap-2 truncate text-left text-blue-600 hover:text-blue-700 hover:underline disabled:cursor-default disabled:text-gray-500 disabled:no-underline"
            onClick={() => onOpenFile(toDocumentItem(record.file), currentPath)}
          >
            <FileTextOutlined className="shrink-0 text-blue-500" />
            <AidpOverflowText>{record.name || "-"}</AidpOverflowText>
          </button>
        ),
    },
    {
      title: t("aidpKnowledge.detailFileType"),
      key: "file_type",
      width: 60,
      render: (_value, record) =>
        record.kind === "folder"
          ? t("aidpKnowledge.folderTypeFolder")
          : record.file.file_type || "-",
    },
    {
      title: t("aidpKnowledge.detailFileSize"),
      key: "file_size",
      width: 70,
      render: (_value, record) =>
        record.kind === "folder" ? "-" : formatFileSize(record.file.file_size),
    },
    {
      title: t("aidpKnowledge.detailCreatedAt"),
      key: "created_at",
      width: 130,
      ellipsis: { showTitle: false },
      render: (_value, record) =>
        record.kind === "folder" ? (
          "-"
        ) : (
          <AidpOverflowText>
            {formatDetailDateTime(
              record.file.created_at || record.file.first_upload_time
            )}
          </AidpOverflowText>
        ),
    },
    {
      title: t("aidpKnowledge.detailUpdateTime"),
      key: "updated_at",
      width: 130,
      ellipsis: { showTitle: false },
      render: (_value, record) =>
        record.kind === "folder" ? (
          "-"
        ) : (
          <AidpOverflowText>
            {formatDetailDateTime(
              record.file.updated_at || record.file.update_time
            )}
          </AidpOverflowText>
        ),
    },
    {
      title: t("aidpKnowledge.detailFileStatus"),
      key: "file_status",
      width: 90,
      render: (_value, record) => {
        if (record.kind === "folder") return "-";
        const meta = folderTreeStatusMeta(record.file.status);
        if (!meta) return "-";
        return (
          <span className="inline-flex items-center gap-2 whitespace-nowrap text-gray-700">
            <i className={`h-2 w-2 shrink-0 rounded-full ${meta.dotClass}`} />
            {meta.labelKey ? t(meta.labelKey) : record.file.status}
          </span>
        );
      },
    },
    {
      title: t("aidpKnowledge.detailOperation"),
      key: "actions",
      fixed: "right",
      width: 150,
      render: (_value, record) => {
        if (record.kind === "folder") {
          const items = folderMenuItems();
          return items.length > 0 ? (
            <Tooltip title={t("aidpKnowledge.moreOperations")}>
              <Dropdown
                trigger={["click"]}
                menu={{
                  items,
                  onClick: ({ key }) => handleFolderMenuClick(record, key),
                }}
              >
                <Button
                  type="text"
                  size="small"
                  icon={<MoreOutlined />}
                  aria-label={t("aidpKnowledge.moreOperations")}
                />
              </Dropdown>
            </Tooltip>
          ) : (
            <Button
              type="link"
              size="small"
              className="px-0"
              onClick={() => openFolder(record.path)}
            >
              {t("aidpKnowledge.folderOpen")}
            </Button>
          );
        }
        const permissions = permissionsForFile(record.file);
        const menuItems = fileMenuItems(record.file);
        return (
          <div className="flex items-center gap-2 whitespace-nowrap">
            <Tooltip title={t("aidpKnowledge.download")}>
              <Button
                type="text"
                size="small"
                icon={<DownloadOutlined />}
                disabled={!record.file.file_uuid || !permissions?.canDownload}
                aria-label={t("aidpKnowledge.download")}
                onClick={() => void handleDownload(record.file)}
              />
            </Tooltip>
            {canEdit && permissions?.canDelete && (
              <Tooltip title={t("common.delete")}>
                <Button
                  type="text"
                  size="small"
                  icon={<DeleteOutlined />}
                  aria-label={t("common.delete")}
                  onClick={() => handleDeleteFile(record.file)}
                />
              </Tooltip>
            )}
            {canEdit && menuItems.length > 0 && (
              <Tooltip title={t("aidpKnowledge.moreOperations")}>
                <Dropdown
                  trigger={["click"]}
                  menu={{
                    items: menuItems,
                    onClick: ({ key }) => handleFileMenuClick(record.file, key),
                  }}
                >
                  <Button
                    type="text"
                    size="small"
                    icon={<MoreOutlined />}
                    aria-label={t("aidpKnowledge.moreOperations")}
                  />
                </Dropdown>
              </Tooltip>
            )}
          </div>
        );
      },
    },
  ];
  const columns = withResizableHeaders(
    baseColumns,
    columnWidths,
    FILE_COLUMN_MIN_WIDTHS,
    setColumnWidths
  );

  const getBreadcrumbDropProps = useCallback(
    (path: string) => ({
      className: `hover:text-blue-600 ${
        breadcrumbDropPath === path
          ? "rounded bg-blue-50 px-1 text-blue-600"
          : ""
      }`,
      onDragOver: (event: React.DragEvent<HTMLButtonElement>) => {
        if (!hasAidpFileMoveDrag(event.dataTransfer)) return;
        event.preventDefault();
        event.stopPropagation();
        event.dataTransfer.dropEffect = "move";
        setBreadcrumbDropPath(path);
      },
      onDragLeave: () => setBreadcrumbDropPath(null),
      onDrop: (event: React.DragEvent<HTMLButtonElement>) =>
        handleInternalMoveDrop(event, path, () => setBreadcrumbDropPath(null)),
    }),
    [breadcrumbDropPath, handleInternalMoveDrop, setBreadcrumbDropPath]
  );

  const updateFileMetadata = async (
    files: AidpDocumentItem[] | null,
    change:
      | { metadata_json: Record<string, string | number | null> }
      | { tag: string[] },
    close: () => void,
    success: string,
    failure: string
  ) => {
    if (!files?.length || odId === null) return;
    try {
      await saveMetadata({
        od_id: Number(odId),
        file_uuid_list: files.map((file) => file.file_uuid),
        ...change,
      });
      message.success(success);
      close();
      refreshAll();
    } catch (error) {
      message.error(getAidpErrorMessage(error, t, failure));
      throw error;
    }
  };

  const handleSaveFileMetadata = (
    metadataJson: Record<string, string | number | null>
  ) =>
    updateFileMetadata(
      metadataFile ? [metadataFile] : null,
      { metadata_json: metadataJson },
      () => setMetadataFile(null),
      t("aidpKnowledge.fileMetadataSaved"),
      t("aidpKnowledge.chunkMetadataSaveFailed")
    );

  const handleSaveBatchFileMetadata = (
    metadataJson: Record<string, string | number | null>
  ) =>
    updateFileMetadata(
      batchMetadataFiles,
      { metadata_json: metadataJson },
      () => setBatchMetadataFiles(null),
      t("aidpKnowledge.batchMetadataSaved"),
      t("aidpKnowledge.chunkMetadataSaveFailed")
    );

  const handleDeleteBatchFileMetadata = (keys: string[]) =>
    updateFileMetadata(
      metadataDeleteFiles,
      { metadata_json: Object.fromEntries(keys.map((key) => [key, null])) },
      () => setMetadataDeleteFiles(null),
      t("aidpKnowledge.batchMetadataDeleteSaved"),
      t("aidpKnowledge.batchMetadataDeleteFailed")
    );

  const handleSaveBatchFileTags = (tags: string[]) =>
    updateFileMetadata(
      tagEditFiles,
      { tag: tags },
      () => setTagEditFiles(null),
      t("aidpKnowledge.batchTagsSaved"),
      t("aidpKnowledge.batchTagsFailed")
    );

  const segments = folderPathSegments(currentPath);
  const folderLabel =
    segments.length > 0
      ? segments[segments.length - 1].label
      : knowledgeBase.kds_name;
  const fileRenameName = splitFileNameExtension(fileRenameTarget?.file_name);

  return {
    columns,
    segments,
    folderLabel,
    fileRenameName,
    folderMenuItems,
    handleFolderMenuClick,
    handleRetryFile,
    fileMenuItems,
    handleFileMenuClick,
    getBreadcrumbDropProps,
    metadataSubmitting,
    handleSaveFileMetadata,
    handleSaveBatchFileMetadata,
    handleDeleteBatchFileMetadata,
    handleSaveBatchFileTags,
  };
};
