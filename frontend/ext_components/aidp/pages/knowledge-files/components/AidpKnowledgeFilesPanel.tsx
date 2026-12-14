// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React from "react";
import { useTranslation } from "react-i18next";

import { Alert, Button, Dropdown, Input, Table, Tooltip } from "antd";
import {
  FolderOpenOutlined,
  MoreOutlined,
  ReloadOutlined,
  SearchOutlined,
  TagsOutlined,
  UploadOutlined,
} from "@ant-design/icons";

import AidpPagination from "@/ext_components/aidp/shared/components/AidpPagination";
import AidpImportDrawer from "@/ext_components/aidp/features/file-import/AidpImportDrawer";
import AidpFileMetadataDrawer from "@/ext_components/aidp/pages/knowledge-files/AidpFileMetadataDrawer";
import AidpBatchMetadataDrawer from "@/ext_components/aidp/pages/knowledge-files/AidpBatchMetadataDrawer";
import AidpBatchMetadataDeleteModal from "@/ext_components/aidp/pages/knowledge-files/AidpBatchMetadataDeleteModal";
import AidpBatchTagModal from "@/ext_components/aidp/pages/knowledge-files/AidpBatchTagModal";
import AidpResizableTitle from "@/ext_components/aidp/pages/knowledge-list/AidpResizableTitle";
import AidpDirectoryLayout from "./AidpDirectoryLayout";
import AidpFilesEmptyState from "@/ext_components/aidp/pages/knowledge-files/components/AidpFilesEmptyState";
import { sumColumnWidths } from "@/ext_components/aidp/pages/knowledge-files/utils/aidpKnowledgeDetailUtils";
import {
  toDocumentItem,
  type AidpKnowledgeFilesPanelProps,
  type FileTableRecord,
} from "./AidpKnowledgeFilesPanel.types";
import { useAidpFilesPanelState } from "../hooks/useAidpFilesPanelState";
import { useAidpFileActions } from "../hooks/useAidpFileActions";
import { useAidpFileMenus } from "../hooks/useAidpFileMenus";

const AidpKnowledgeFilesPanel: React.FC<AidpKnowledgeFilesPanelProps> = (
  props
) => {
  const { t } = useTranslation();
  const { knowledgeBase, canEdit, isAvailable, onOpenFile, withFolders } =
    props;
  const state = useAidpFilesPanelState(props);
  const actions = useAidpFileActions(state, knowledgeBase, canEdit);
  const menus = useAidpFileMenus(
    state,
    actions,
    knowledgeBase,
    canEdit,
    onOpenFile
  );
  const {
    message,
    currentPath,
    globalKeywordInput,
    setGlobalKeywordInput,
    globalKeyword,
    folderKeyword,
    activePage,
    setActivePage,
    totalReliable,
    hasMore,
    selectedFileKeys,
    setSelectedFileKeys,
    importState,
    setImportState,
    setFileMoveRequest,
    metadataFile,
    setMetadataFile,
    batchMetadataFiles,
    setBatchMetadataFiles,
    metadataDeleteFiles,
    setMetadataDeleteFiles,
    tagEditFiles,
    setTagEditFiles,
    metadataSubmitting,
    odId,
    metadataFields,
    tagOptions,
    moveFailures,
    setMoveFailures,
    deleteFailures,
    setDeleteFailures,
    movingFileUuids,
    displayedFiles,
    displayedTotal,
    displayedLoading,
    displayedError,
    flatListActive,
    refreshAll,
    openImport,
    rows,
    showEmptyState,
    selectedFileUuids,
    selectedMovableUuids,
  } = state;
  const { getTableRowProps, handleBatchDeleteFiles } = actions;
  const {
    columns,
    folderLabel,
    handleSaveFileMetadata,
    handleSaveBatchFileMetadata,
    handleDeleteBatchFileMetadata,
    handleSaveBatchFileTags,
  } = menus;

  const selectedToolbarFiles = displayedFiles.filter(
    (file) =>
      Boolean(file.file_uuid) &&
      selectedFileKeys.includes(`file:${file.file_uuid}`)
  );
  const toolbarNoSelection = selectedFileKeys.length === 0;
  const toolbarSelectionInvalid =
    selectedToolbarFiles.length !== selectedFileKeys.length;
  const toolbarOverLimit = selectedToolbarFiles.length > 100;
  const batchMetadataMenuItems = [
    {
      key: "metadata-add",
      icon: <TagsOutlined />,
      label: t("aidpKnowledge.batchMetadataTitle"),
      disabled:
        toolbarNoSelection ||
        toolbarSelectionInvalid ||
        toolbarOverLimit ||
        metadataFields.length === 0,
    },
    {
      key: "metadata-delete",
      icon: <TagsOutlined />,
      label: t("aidpKnowledge.batchMetadataDeleteTitle"),
      disabled:
        toolbarNoSelection ||
        toolbarSelectionInvalid ||
        toolbarOverLimit ||
        metadataFields.length === 0,
    },
    {
      key: "metadata-tag",
      icon: <TagsOutlined />,
      label: t("aidpKnowledge.batchTagsTitle"),
      disabled:
        toolbarNoSelection ||
        toolbarSelectionInvalid ||
        toolbarOverLimit ||
        tagOptions.length === 0,
    },
  ];
  const handleBatchMetadataMenuClick = ({ key }: { key: string }) => {
    if (toolbarNoSelection) return;
    if (toolbarSelectionInvalid) {
      message.warning(t("aidpKnowledge.batchMetadataUnavailable"));
      return;
    }
    if (toolbarOverLimit) {
      message.warning(t("aidpKnowledge.batchMetadataFileLimit", { max: 100 }));
      return;
    }
    const files = selectedToolbarFiles.map(toDocumentItem);
    if (key === "metadata-add") setBatchMetadataFiles(files);
    if (key === "metadata-delete") setMetadataDeleteFiles(files);
    if (key === "metadata-tag") setTagEditFiles(files);
  };

  const fileList = showEmptyState ? (
    <AidpFilesEmptyState
      keyword={flatListActive ? globalKeyword : folderKeyword}
      folderLabel={folderLabel}
      isRoot={currentPath === "/"}
      canUpload={canEdit && isAvailable}
      onDropFiles={(droppedFiles) => openImport(currentPath, droppedFiles)}
    />
  ) : (
    <>
      <Table<FileTableRecord>
        rowKey={(record) => record.key}
        columns={columns}
        dataSource={rows}
        loading={displayedLoading}
        onRow={withFolders ? getTableRowProps : undefined}
        rowSelection={
          canEdit
            ? {
                selectedRowKeys: selectedFileKeys,
                onChange: (keys) => setSelectedFileKeys(keys),
                getCheckboxProps: (record) => {
                  if (record.kind === "folder") {
                    return { disabled: true };
                  }
                  const permissions = state.permissionsForFile(record.file);
                  return {
                    disabled:
                      !permissions ||
                      (!permissions.canDelete && !permissions.canMove),
                  };
                },
              }
            : undefined
        }
        pagination={false}
        components={{
          header: { cell: AidpResizableTitle },
        }}
        scroll={{ x: sumColumnWidths(columns) }}
        size="middle"
      />
      <div className="mt-4 shrink-0 border-t border-gray-200 py-3">
        <AidpPagination
          currentPage={activePage.page}
          pageSize={activePage.pageSize}
          total={displayedTotal}
          totalReliable={totalReliable}
          hasMore={hasMore}
          selectedCount={selectedFileKeys.length}
          selectionHint={
            withFolders && selectedFileUuids.length > 0
              ? t("aidpKnowledge.fileDragHintShort")
              : undefined
          }
          onPageChange={(page) =>
            setActivePage((current) => ({ ...current, page }))
          }
          onPageSizeChange={(pageSize) => setActivePage({ page: 1, pageSize })}
        />
      </div>
    </>
  );

  return (
    <section className="flex min-h-[420px] grow shrink-0 basis-auto flex-col bg-white">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <Input
          allowClear
          prefix={<SearchOutlined className="text-gray-400" />}
          value={globalKeywordInput}
          onChange={(event) => setGlobalKeywordInput(event.target.value)}
          placeholder={t("aidpKnowledge.detailFileSearchAll")}
          style={{ width: 240, maxWidth: "100%" }}
        />
        <div className="flex items-center gap-2">
          <Tooltip title={t("aidpKnowledge.refresh")}>
            <Button
              aria-label={t("aidpKnowledge.refresh")}
              icon={<ReloadOutlined spin={displayedLoading} />}
              onClick={refreshAll}
            />
          </Tooltip>
          {canEdit && withFolders && (
            <Button
              icon={<FolderOpenOutlined />}
              aria-label={t("aidpKnowledge.fileMoveAction")}
              disabled={
                selectedFileUuids.length === 0 || movingFileUuids.length > 0
              }
              onClick={() => {
                if (selectedMovableUuids.length !== selectedFileUuids.length) {
                  message.warning(
                    t("aidpKnowledge.statusActionBlocked", {
                      count:
                        selectedFileUuids.length - selectedMovableUuids.length,
                    })
                  );
                  return;
                }
                setFileMoveRequest({
                  fileUuids: selectedMovableUuids,
                  title: t("aidpKnowledge.fileMoveTitleCount", {
                    count: selectedMovableUuids.length,
                  }),
                });
              }}
            >
              {t("aidpKnowledge.fileMoveAction")}
            </Button>
          )}
          {canEdit && (
            <Button
              disabled={selectedFileUuids.length === 0}
              onClick={handleBatchDeleteFiles}
            >
              {t("common.delete")}
            </Button>
          )}
          {canEdit && odId !== null && (
            <Dropdown
              trigger={["click"]}
              menu={{
                items: batchMetadataMenuItems,
                onClick: handleBatchMetadataMenuClick,
              }}
            >
              <Button icon={<MoreOutlined />}>
                {t("aidpKnowledge.moreOperations")}
              </Button>
            </Dropdown>
          )}
          {canEdit && isAvailable && (
            <Button
              type="primary"
              icon={<UploadOutlined />}
              onClick={() => openImport(currentPath)}
            >
              {t("aidpKnowledge.importFile")}
            </Button>
          )}
        </div>
      </div>

      {displayedError && (
        <Alert type="error" showIcon title={displayedError} className="mb-4" />
      )}

      {moveFailures && (
        <Alert
          type={moveFailures.successCount > 0 ? "warning" : "error"}
          showIcon
          closable
          onClose={() => setMoveFailures(null)}
          className="mb-4"
          title={t("aidpKnowledge.fileMoveResultTitle", {
            success: moveFailures.successCount,
            failed: moveFailures.failedCount,
          })}
          description={
            <div>
              <div className="mb-1 text-xs text-gray-500">
                {t("aidpKnowledge.fileMoveFailureTarget", {
                  folder: moveFailures.targetFolder,
                })}
              </div>
              <ul className="max-h-40 overflow-auto">
                {moveFailures.items.map((item) => (
                  <li key={item.fileUuid}>
                    <span className="font-medium">{item.fileName}</span>
                    {"："}
                    {item.reason}
                  </li>
                ))}
              </ul>
            </div>
          }
        />
      )}

      {deleteFailures && (
        <Alert
          type={deleteFailures.successCount > 0 ? "warning" : "error"}
          showIcon
          closable
          onClose={() => setDeleteFailures(null)}
          className="mb-4"
          title={t("aidpKnowledge.deleteFilesResultTitle", {
            success: deleteFailures.successCount,
            failed: deleteFailures.failedCount,
          })}
          description={
            <ul className="max-h-40 overflow-auto">
              {deleteFailures.items.map((item) => (
                <li key={item.fileUuid}>
                  <span className="font-medium">{item.fileName}</span>
                  {"："}
                  {item.reason}
                </li>
              ))}
            </ul>
          }
        />
      )}

      {withFolders ? (
        <AidpDirectoryLayout
          knowledgeBase={knowledgeBase}
          canEdit={canEdit}
          isAvailable={isAvailable}
          state={state}
          actions={actions}
          menus={menus}
        >
          {fileList}
        </AidpDirectoryLayout>
      ) : (
        <div className="flex min-w-0 flex-auto flex-col">{fileList}</div>
      )}

      <AidpImportDrawer
        open={importState.open}
        title={t("aidpKnowledge.importDrawerTitle")}
        knowledgeBase={knowledgeBase}
        defaultFolderPath={importState.target}
        initialFiles={importState.files}
        onClose={() => {
          setImportState({ open: false, target: "/", files: [] });
        }}
        onUploadComplete={refreshAll}
      />

      <AidpFileMetadataDrawer
        open={metadataFile !== null}
        fileName={metadataFile?.file_name ?? ""}
        odId={odId}
        metadataFields={metadataFields}
        submitting={metadataSubmitting}
        onClose={() => {
          if (!metadataSubmitting) setMetadataFile(null);
        }}
        onSave={handleSaveFileMetadata}
      />

      <AidpBatchMetadataDrawer
        open={batchMetadataFiles !== null}
        files={(batchMetadataFiles ?? []).map((file) => ({
          name: file.file_name,
          type: file.file_type,
        }))}
        metadataFields={metadataFields}
        submitting={metadataSubmitting}
        formKey={`files:${(batchMetadataFiles ?? [])
          .map((file) => file.file_uuid)
          .join(",")}:${odId ?? "none"}`}
        onClose={() => {
          if (!metadataSubmitting) setBatchMetadataFiles(null);
        }}
        onSave={handleSaveBatchFileMetadata}
      />

      <AidpBatchMetadataDeleteModal
        open={metadataDeleteFiles !== null}
        metadataFields={metadataFields}
        count={metadataDeleteFiles?.length ?? 0}
        mode="file"
        submitting={metadataSubmitting}
        onClose={() => {
          if (!metadataSubmitting) setMetadataDeleteFiles(null);
        }}
        onSubmit={handleDeleteBatchFileMetadata}
      />

      <AidpBatchTagModal
        open={tagEditFiles !== null}
        tagOptions={tagOptions}
        count={tagEditFiles?.length ?? 0}
        mode="file"
        submitting={metadataSubmitting}
        onClose={() => {
          if (!metadataSubmitting) setTagEditFiles(null);
        }}
        onSubmit={handleSaveBatchFileTags}
      />
    </section>
  );
};

export default AidpKnowledgeFilesPanel;
