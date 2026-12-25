// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React from "react";
import { useTranslation } from "react-i18next";
import { Button, Input, Tooltip } from "antd";
import { SearchOutlined } from "@ant-design/icons";

import type { AidpFilesPanelState } from "../hooks/useAidpFilesPanelState";
import type { AidpFileActions } from "../hooks/useAidpFileActions";
import type { useAidpFileMenus } from "../hooks/useAidpFileMenus";
import type { AidpKnowledgeFilesPanelProps } from "./AidpKnowledgeFilesPanel.types";
import AidpFolderTree from "@/ext_components/aidp/pages/knowledge-files/components/AidpFolderTree";
import AidpFolderNameModal from "@/ext_components/aidp/pages/knowledge-files/components/AidpFolderNameModal";
import AidpFolderPickerModal from "@/ext_components/aidp/pages/knowledge-files/components/AidpFolderPickerModal";
import panelStyles from "@/ext_components/aidp/pages/knowledge-files/components/AidpKnowledgeFilesPanel.module.css";
import { parentFolderPath } from "@/ext_components/aidp/pages/knowledge-files/utils/aidpFolderUtils";

type DirectoryLayoutProps = Pick<
  AidpKnowledgeFilesPanelProps,
  "knowledgeBase" | "canEdit" | "isAvailable"
> & {
  children: React.ReactNode;
  state: AidpFilesPanelState;
  actions: AidpFileActions;
  menus: ReturnType<typeof useAidpFileMenus>;
};

export default function AidpDirectoryLayout({
  children,
  knowledgeBase,
  canEdit,
  isAvailable,
  state,
  actions,
  menus,
}: DirectoryLayoutProps) {
  const { t } = useTranslation();
  const {
    message,
    currentPath,
    folderKeywordInput,
    setFolderKeywordInput,
    folderSearchOpen,
    setFolderSearchOpen,
    treeReloadToken,
    folderNameDialog,
    setFolderNameDialog,
    folderNameSaving,
    folderNameError,
    setFolderNameError,
    folderMoveTarget,
    setFolderMoveTarget,
    fileMoveRequest,
    setFileMoveRequest,
    fileRenameTarget,
    setFileRenameTarget,
    fileRenameSaving,
    flatListActive,
    openFolder,
    beginDroppedImport,
    appendDroppedImportFiles,
    finishDroppedImport,
  } = state;
  const {
    performFileMove,
    handleDeleteFolder,
    submitFolderName,
    handleMoveFolder,
    handleMoveFile,
    handleRenameFile,
  } = actions;
  const { segments, fileRenameName, getBreadcrumbDropProps } = menus;

  return (
    <>
      <div className="flex min-h-0 flex-auto gap-4 border-b border-gray-200">
        <aside
          className={`min-h-[240px] w-[240px] min-w-[200px] shrink-0 overflow-auto border-r border-gray-200 pr-2 ${panelStyles.folderRail}`}
        >
          <AidpFolderTree
            knowledgeBaseId={knowledgeBase.kds_id}
            rootLabel={knowledgeBase.kds_name}
            selectedPath={currentPath}
            onSelect={openFolder}
            reloadToken={treeReloadToken}
            onDropStart={
              canEdit && isAvailable
                ? (path) => beginDroppedImport(path)
                : undefined
            }
            onDropFiles={
              canEdit && isAvailable
                ? (path, droppedFiles) =>
                    appendDroppedImportFiles(path, droppedFiles)
                : undefined
            }
            onDropFinish={
              canEdit && isAvailable
                ? (path) => finishDroppedImport(path)
                : undefined
            }
            onMoveFiles={
              canEdit && isAvailable
                ? (path, fileUuids) => void performFileMove(fileUuids, path)
                : undefined
            }
            onCreateFolder={
              canEdit
                ? (parentPath) =>
                    setFolderNameDialog({ mode: "create", parentPath })
                : undefined
            }
            onRenameFolder={
              canEdit
                ? (target) => setFolderNameDialog({ mode: "rename", target })
                : undefined
            }
            onMoveFolder={canEdit ? setFolderMoveTarget : undefined}
            onDeleteFolder={canEdit ? handleDeleteFolder : undefined}
          />
        </aside>

        <div className="flex min-w-0 flex-1 flex-col">
          {segments.length > 0 && (
            <div className="mb-2 flex flex-wrap items-center gap-1 text-xs text-gray-500">
              <button
                type="button"
                {...getBreadcrumbDropProps("/")}
                onClick={() => openFolder("/")}
              >
                {knowledgeBase.kds_name}
              </button>
              {segments.map((segment) => (
                <React.Fragment key={segment.path}>
                  <span>/</span>
                  <button
                    type="button"
                    {...getBreadcrumbDropProps(segment.path)}
                    onClick={() => openFolder(segment.path)}
                  >
                    {segment.label}
                  </button>
                </React.Fragment>
              ))}
            </div>
          )}

          {!flatListActive && (
            <div className="mb-2 flex items-center justify-end gap-2">
              {folderSearchOpen ? (
                <Input
                  allowClear
                  autoFocus
                  size="small"
                  prefix={<SearchOutlined className="text-gray-400" />}
                  value={folderKeywordInput}
                  onChange={(event) =>
                    setFolderKeywordInput(event.target.value)
                  }
                  placeholder={t("aidpKnowledge.detailFileSearchInFolder")}
                  style={{ width: 220 }}
                />
              ) : (
                <Tooltip title={t("aidpKnowledge.detailFileSearchInFolder")}>
                  <Button
                    type="text"
                    size="small"
                    icon={<SearchOutlined />}
                    aria-label={t("aidpKnowledge.detailFileSearchInFolder")}
                    onClick={() => setFolderSearchOpen(true)}
                  />
                </Tooltip>
              )}
            </div>
          )}

          {children}
        </div>
      </div>

      <AidpFolderNameModal
        open={folderNameDialog !== null}
        title={
          folderNameDialog?.mode === "rename"
            ? t("aidpKnowledge.folderRenameTitle")
            : t("aidpKnowledge.folderCreateTitle")
        }
        label={t("aidpKnowledge.folderNameLabel")}
        initialValue={
          folderNameDialog?.mode === "rename"
            ? folderNameDialog.target.name
            : ""
        }
        placeholder={t("aidpKnowledge.folderNameLabel")}
        confirmLoading={folderNameSaving}
        errorMessage={folderNameError}
        onCancel={() => {
          setFolderNameDialog(null);
          setFolderNameError(null);
        }}
        onSubmit={(name) => void submitFolderName(name)}
      />

      <AidpFolderPickerModal
        open={folderMoveTarget !== null}
        knowledgeBaseId={knowledgeBase.kds_id}
        rootLabel={knowledgeBase.kds_name}
        title={t("aidpKnowledge.folderMoveTitle", {
          name: folderMoveTarget?.name || "",
        })}
        initialPath={
          folderMoveTarget
            ? parentFolderPath(folderMoveTarget.path)
            : currentPath
        }
        preselect={false}
        invalidPrefix={folderMoveTarget?.path}
        invalidHint={t("aidpKnowledge.folderMoveInvalidHint")}
        onCancel={() => setFolderMoveTarget(null)}
        onSelect={(path) => void handleMoveFolder(path)}
      />

      <AidpFolderPickerModal
        open={fileMoveRequest !== null}
        knowledgeBaseId={knowledgeBase.kds_id}
        rootLabel={knowledgeBase.kds_name}
        title={fileMoveRequest?.title || t("aidpKnowledge.fileMove")}
        initialPath={currentPath}
        preselect={false}
        disabledPath={currentPath}
        disabledHint={t("aidpKnowledge.fileMoveSameFolder")}
        onCancel={() => setFileMoveRequest(null)}
        onSelect={(path) => void handleMoveFile(path)}
      />

      <AidpFolderNameModal
        open={fileRenameTarget !== null}
        title={t("aidpKnowledge.fileRenameTitle")}
        label={t("aidpKnowledge.fileNameLabel")}
        initialValue={fileRenameName.stem}
        suffix={fileRenameName.extension || undefined}
        confirmLoading={fileRenameSaving}
        onCancel={() => setFileRenameTarget(null)}
        onSubmit={(name) => {
          if (/[/\\]/.test(name)) {
            message.error(t("aidpKnowledge.fileNameInvalid"));
            return;
          }
          void handleRenameFile(`${name}${fileRenameName.extension}`);
        }}
      />
    </>
  );
}
