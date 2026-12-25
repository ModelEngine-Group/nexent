// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React, { useEffect, useEffectEvent, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { App, Button, Drawer, Input, Spin, Tooltip } from "antd";
import { DeleteOutlined, FolderOpenOutlined } from "@ant-design/icons";

import { aidpTextTooltipProps } from "@/ext_components/aidp/shared/components/AidpOverflowText";
import { useDeployment } from "@/components/providers/deploymentProvider";
import UploadFileIcon from "@/components/upload-center/UploadFileIcon";

import { AIDP_ACCEPT_STRING } from "@/ext_components/aidp/features/file-import/uploadConstants";
import type { AidpKnowledgeBaseItem } from "@/ext_components/aidp/shared/types/knowledge";
import {
  selectAidpUploadFiles,
  aidpUploadTransport,
  aidpFlatUploadTransport,
} from "@/ext_components/aidp/shared/services/aidpUploadCenterAdapter";
import { useAidpFileDrop } from "@/ext_components/aidp/pages/knowledge-files/hooks/useAidpFileDrop";
import {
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
  /** Dropped folders are still being read into `initialFiles`. */
  readingDropped?: boolean;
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
        <Tooltip {...aidpTextTooltipProps} title={row.relativePath}>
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
  readingDropped = false,
  onClose,
  onUploadComplete,
}) => {
  const { t, i18n } = useTranslation();
  const { message } = App.useApp();
  const { enqueue } = useUploadCenter();
  const { aidpPocMode } = useDeployment();
  const transport = aidpPocMode ? aidpUploadTransport : aidpFlatUploadTransport;
  const { supportsTargetFolder, maxFilesTotal, maxBytesTotal } =
    transport.capabilities;
  const [rows, setRows] = useState<AidpDroppedFile[]>([]);
  const [targetFolder, setTargetFolder] = useState("/");
  const [pickerOpen, setPickerOpen] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [dropReading, setDropReading] = useState(false);
  const rowsRef = useRef<AidpDroppedFile[]>([]);
  const previousInitialFilesRef = useRef<AidpDroppedFile[]>([]);
  const previousSessionRef = useRef<{ open: boolean; target: string }>({
    open: false,
    target: "/",
  });
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const replaceRows = (next: AidpDroppedFile[]) => {
    rowsRef.current = next;
    setRows(next);
  };

  const addFiles = (incoming: AidpDroppedFile[], current = rowsRef.current) => {
    const { accepted, duplicates, overCount, overSize } = selectAidpUploadFiles(
      [...current, ...incoming]
    );
    if (overCount.length || overSize.length) {
      message.error(
        t("uploadCenter.selectionLimit", {
          maxFiles: maxFilesTotal,
          maxSize: maxBytesTotal / 1024 ** 3,
        })
      );
    } else if (duplicates.length) {
      message.warning(
        t("uploadCenter.duplicateSelection", { count: duplicates.length })
      );
    }
    replaceRows(accepted);
  };

  const resetSelection = useEffectEvent(() => {
    const previousSession = previousSessionRef.current;
    const sessionChanged =
      previousSession.open !== open ||
      previousSession.target !== defaultFolderPath;
    previousSessionRef.current = { open, target: defaultFolderPath };

    if (!open) {
      previousInitialFilesRef.current = [];
      replaceRows([]);
      return;
    }
    if (sessionChanged) {
      setTargetFolder(normalizeFolderPath(defaultFolderPath));
      previousInitialFilesRef.current = [];
      replaceRows([]);
    }
    const incoming = initialFiles ?? [];
    if (!incoming.length) return;
    // Dropped folders arrive incrementally: append only files not staged yet
    // so rows removed by the user stay removed while the read continues.
    const known = new Set(previousInitialFilesRef.current);
    const fresh = incoming.filter((item) => !known.has(item));
    previousInitialFilesRef.current = [
      ...previousInitialFilesRef.current,
      ...fresh,
    ];
    if (fresh.length) addFiles(fresh);
  });

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- The drawer stays mounted across imports with different staged files.
    resetSelection();
  }, [open, defaultFolderPath, initialFiles]);

  const handleDrop = useAidpFileDrop(addFiles, {
    onReadingChange: setDropReading,
  });

  const handleFileInput = (event: React.ChangeEvent<HTMLInputElement>) => {
    addFiles(filesFromPicker(event.target.files ?? []));
    event.target.value = "";
  };

  const handleImport = () => {
    enqueue({
      files: rows,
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
        rows.length === 1
          ? rows[0].relativePath
          : t("uploadCenter.fileCountLabel", { count: rows.length }),
      onComplete: onUploadComplete,
    });
    onClose();
  };

  const removeRow = (row: AidpDroppedFile) =>
    replaceRows(rowsRef.current.filter((item) => item !== row));

  return (
    <>
      <Drawer
        className={styles.drawer}
        title={title}
        placement="right"
        size={764}
        open={open}
        onClose={onClose}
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
              <Button autoInsertSpace={false} onClick={onClose}>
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
            void handleDrop(event.dataTransfer);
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
                {(readingDropped || dropReading) && (
                  <div className={styles.readingHint} role="status">
                    <Spin size="small" />
                    <span>{t("aidpKnowledge.importReadingDropped")}</span>
                  </div>
                )}
                {rows.length === 0 ? (
                  readingDropped || dropReading ? null : (
                    <div className={styles.emptyState}>
                      {t("aidpKnowledge.importEmpty")}
                    </div>
                  )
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
