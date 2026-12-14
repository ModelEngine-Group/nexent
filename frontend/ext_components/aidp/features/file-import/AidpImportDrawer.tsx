// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React, { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { App, Button, Drawer, Input, Tooltip } from "antd";
import { DeleteOutlined, FolderOpenOutlined } from "@ant-design/icons";

import { useDeployment } from "@/components/providers/deploymentProvider";
import UploadFileIcon from "@/components/upload-center/UploadFileIcon";

import { AIDP_ACCEPT_STRING } from "@/ext_components/aidp/features/file-import/uploadConstants";
import type { AidpKnowledgeBaseItem } from "@/ext_components/aidp/shared/types/knowledge";
import {
  AIDP_UPLOAD_CAPABILITIES,
  aidpUploadTransport,
  aidpFlatUploadTransport,
} from "@/ext_components/aidp/shared/services/aidpUploadCenterAdapter";
import {
  collectDroppedFiles,
  filesFromPicker,
  type AidpDroppedFile,
} from "@/ext_components/aidp/pages/knowledge-files/utils/aidpDropFiles";
import { normalizeFolderPath } from "@/ext_components/aidp/pages/knowledge-files/utils/aidpFolderUtils";
import { formatFileSize } from "@/ext_components/aidp/pages/knowledge-files/utils/aidpKnowledgeDetailUtils";
import { useUploadCenter } from "@/hooks/upload/useUploadCenter";
import AidpFolderPickerModal from "@/ext_components/aidp/pages/knowledge-files/components/AidpFolderPickerModal";

import styles from "@/ext_components/aidp/features/file-import/AidpImportDrawer.module.css";

interface AidpImportDrawerProps {
  open: boolean;
  title: string;
  knowledgeBase: AidpKnowledgeBaseItem;
  /** Destination preselected when the drawer opens. */
  defaultFolderPath?: string;
  /** Files dropped on a tree node, staged before the user confirms. */
  initialFiles?: AidpDroppedFile[];
  onClose: () => void;
  /** Called after all queued files reach a terminal state. */
  onUploadComplete?: () => void;
}

const SelectionRow: React.FC<{
  row: AidpDroppedFile;
  onRemove: (row: AidpDroppedFile) => void;
}> = ({ row, onRemove }) => {
  const { t } = useTranslation();
  return (
    <div className={`${styles.fileRow} ${styles.selectionRow}`}>
      <UploadFileIcon />
      <div className={styles.fileText}>
        <Tooltip title={row.relativePath}>
          <div className={styles.fileName}>{row.relativePath}</div>
        </Tooltip>
        <div className={styles.fileDetail}>{formatFileSize(row.file.size)}</div>
      </div>
      <Button
        className={styles.deleteButton}
        type="text"
        icon={<DeleteOutlined />}
        aria-label={`${t("common.delete")} ${row.relativePath}`}
        onClick={() => onRemove(row)}
      />
    </div>
  );
};

const AidpImportDrawer: React.FC<AidpImportDrawerProps> = ({
  open,
  title,
  knowledgeBase,
  defaultFolderPath = "/",
  initialFiles,
  onClose,
  onUploadComplete,
}) => {
  const { t, i18n } = useTranslation();
  const { message } = App.useApp();
  const { enqueue } = useUploadCenter();
  const { aidpPocMode } = useDeployment();
  const transport = aidpPocMode ? aidpUploadTransport : aidpFlatUploadTransport;
  const { supportsTargetFolder } = transport.capabilities;
  const [rows, setRows] = useState<AidpDroppedFile[]>([]);
  const [targetFolder, setTargetFolder] = useState("/");
  const [pickerOpen, setPickerOpen] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const rowsRef = useRef<AidpDroppedFile[]>([]);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const replaceRows = useCallback((next: AidpDroppedFile[]) => {
    rowsRef.current = next;
    setRows(next);
  }, []);

  useEffect(() => {
    /* eslint-disable react-hooks/set-state-in-effect -- Opening/closing the drawer must start from the caller's staged files and folder. */
    if (!open) {
      replaceRows([]);
      return;
    }
    setTargetFolder(normalizeFolderPath(defaultFolderPath));
    replaceRows(initialFiles ?? []);
    /* eslint-enable react-hooks/set-state-in-effect */
  }, [defaultFolderPath, initialFiles, open, replaceRows]);

  const addFiles = useCallback(
    (incoming: AidpDroppedFile[]) => {
      if (incoming.length === 0) return;
      const current = rowsRef.current;
      const seen = new Set(current.map((row) => row.file.name));
      const next = [...current];
      let duplicateCount = 0;
      let limitCount = 0;
      let currentBytes = current.reduce((sum, row) => sum + row.file.size, 0);
      for (const row of incoming) {
        const key = row.file.name;
        if (seen.has(key)) {
          duplicateCount += 1;
          continue;
        }
        if (
          next.length >= AIDP_UPLOAD_CAPABILITIES.maxFilesTotal ||
          currentBytes + row.file.size > AIDP_UPLOAD_CAPABILITIES.maxBytesTotal
        ) {
          limitCount += 1;
          continue;
        }
        seen.add(key);
        next.push(row);
        currentBytes += row.file.size;
      }
      if (limitCount > 0) {
        message.error(
          t("uploadCenter.selectionLimit", {
            maxFiles: AIDP_UPLOAD_CAPABILITIES.maxFilesTotal,
            maxSize: Math.round(
              AIDP_UPLOAD_CAPABILITIES.maxBytesTotal / (1024 * 1024 * 1024)
            ),
          })
        );
      } else if (duplicateCount > 0) {
        message.warning(
          t("uploadCenter.duplicateSelection", { count: duplicateCount })
        );
      }
      replaceRows(next);
    },
    [message, replaceRows, t]
  );

  const handleFileInput = (event: React.ChangeEvent<HTMLInputElement>) => {
    addFiles(filesFromPicker(event.target.files ?? []));
    event.target.value = "";
  };

  const handleClose = useCallback(() => {
    replaceRows([]);
    onClose();
  }, [onClose, replaceRows]);

  const handleImport = useCallback(() => {
    if (
      !supportsTargetFolder &&
      rowsRef.current.some((row) => row.relativePath.includes("/"))
    ) {
      message.warning(t("aidpKnowledge.folderUploadUnsupported"));
      return;
    }
    enqueue({
      files: rowsRef.current.map((row) => ({
        file: row.file,
        relativePath: row.relativePath,
      })),
      context: {
        knowledgeBaseId: knowledgeBase.kds_id,
        knowledgeBaseName: knowledgeBase.kds_name,
        targetFolder: supportsTargetFolder
          ? normalizeFolderPath(targetFolder)
          : undefined,
        language: i18n.language,
        translate: t,
      },
      transport,
      sourceLabel:
        rowsRef.current.length === 1
          ? rowsRef.current[0].relativePath
          : t("uploadCenter.fileCountLabel", {
              count: rowsRef.current.length,
            }),
      onComplete: onUploadComplete,
    });
    replaceRows([]);
    onClose();
  }, [
    enqueue,
    message,
    supportsTargetFolder,
    transport,
    i18n.language,
    knowledgeBase.kds_id,
    knowledgeBase.kds_name,
    onClose,
    onUploadComplete,
    replaceRows,
    t,
    targetFolder,
  ]);

  const removeRow = useCallback(
    (row: AidpDroppedFile) => {
      replaceRows(
        rowsRef.current.filter(
          (item) =>
            !(item.relativePath === row.relativePath && item.file === row.file)
        )
      );
    },
    [replaceRows]
  );

  return (
    <>
      <Drawer
        className={styles.drawer}
        title={title}
        placement="right"
        size={764}
        open={open}
        onClose={handleClose}
        destroyOnHidden
        styles={{
          body: {
            minHeight: 0,
            padding: 24,
            display: "flex",
            flexDirection: "column",
            overflow: "hidden",
          },
          footer: { padding: "16px 24px" },
        }}
        footer={
          <div className={styles.footer}>
            <div className={styles.footerActions}>
              <Button autoInsertSpace={false} onClick={handleClose}>
                {t("common.cancel")}
              </Button>
              <Button
                autoInsertSpace={false}
                type="primary"
                disabled={rows.length === 0}
                onClick={handleImport}
              >
                {t("aidpKnowledge.importAction")}
              </Button>
            </div>
          </div>
        }
      >
        <div
          className={styles.drawerBody}
          onDragOver={(event) => {
            event.preventDefault();
            event.dataTransfer.dropEffect = "copy";
            setDragOver(true);
          }}
          onDragLeave={(event) => {
            if (
              !event.currentTarget.contains(event.relatedTarget as Node | null)
            ) {
              setDragOver(false);
            }
          }}
          onDrop={(event) => {
            event.preventDefault();
            setDragOver(false);
            void collectDroppedFiles(event.dataTransfer)
              .then(addFiles)
              .catch(() => message.error(t("aidpKnowledge.importReadFailed")));
          }}
        >
          <div className={styles.importIntro}>
            {t("aidpKnowledge.importDescription")}
          </div>

          {supportsTargetFolder && (
            <div className={styles.targetSection}>
              <label
                className={styles.targetLabel}
                htmlFor="aidp-target-folder"
              >
                <span className={styles.required}>*</span>
                {t("aidpKnowledge.uploadTargetLabel")}
              </label>
              <div className={styles.targetRow}>
                <Input
                  id="aidp-target-folder"
                  value={targetFolder}
                  onChange={(event) => setTargetFolder(event.target.value)}
                  onBlur={() =>
                    setTargetFolder((current) => normalizeFolderPath(current))
                  }
                  placeholder="/"
                />
                <Button
                  autoInsertSpace={false}
                  icon={<FolderOpenOutlined />}
                  onClick={() => setPickerOpen(true)}
                >
                  {t("aidpKnowledge.browseFolder")}
                </Button>
              </div>
            </div>
          )}

          <div className={styles.uploadSection}>
            <Button
              autoInsertSpace={false}
              className={styles.selectButton}
              onClick={() => fileInputRef.current?.click()}
            >
              {t("aidpKnowledge.selectFiles")}
            </Button>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              hidden
              accept={AIDP_ACCEPT_STRING}
              onChange={handleFileInput}
            />

            <div
              className={`${styles.dropArea} ${
                dragOver ? styles.dropAreaActive : ""
              }`}
            >
              <div className={styles.formatsHint}>
                {t("aidpKnowledge.uploadHintFormats")}
              </div>
              <div className={styles.fileList} aria-live="polite">
                {rows.length === 0 ? (
                  <div className={styles.emptyState}>
                    {t("aidpKnowledge.importEmpty")}
                  </div>
                ) : (
                  rows.map((row) => (
                    <SelectionRow
                      key={`${row.relativePath}|${row.file.name}|${row.file.size}|${row.file.lastModified}`}
                      row={row}
                      onRemove={removeRow}
                    />
                  ))
                )}
              </div>
            </div>
          </div>
        </div>
      </Drawer>

      {supportsTargetFolder && (
        <AidpFolderPickerModal
          open={pickerOpen}
          knowledgeBaseId={knowledgeBase.kds_id}
          rootLabel={knowledgeBase.kds_name}
          title={t("aidpKnowledge.uploadTargetPickerTitle")}
          initialPath={targetFolder}
          onCancel={() => setPickerOpen(false)}
          onSelect={(path) => {
            setTargetFolder(path);
            setPickerOpen(false);
          }}
        />
      )}
    </>
  );
};

export default AidpImportDrawer;
