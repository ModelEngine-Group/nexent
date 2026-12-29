// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useDeployment } from "@/components/providers/deploymentProvider";
import { useFilePreviewDisabled } from "@/hooks/useFilePreviewDisabled";
import dynamic from "next/dynamic";
import React, { useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { App, Button, ConfigProvider, Tooltip } from "antd";
import {
  ArrowLeftOutlined,
  DownloadOutlined,
  ExpandOutlined,
} from "@ant-design/icons";

import AidpOverflowText from "@/ext_components/aidp/shared/components/AidpOverflowText";
import type { AidpDocumentItem } from "@/ext_components/aidp/shared/types/management";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import { FilePreviewDrawer } from "@/components/common/filePreviewDrawer";
import { getAidpDownloadFilename } from "@/ext_components/aidp/shared/utils/aidpDownloadFilename";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import log from "@/lib/logger";
import AidpSemanticChunksPanel from "../knowledge-files/AidpSemanticChunksPanel";
import type { WordChunkPosition } from "../knowledge-files/hooks/useAidpChunkOutlineSync";
import type { AidpKbBindingInput } from "../knowledge-files/hooks/useAidpChunkMetadata";
import AidpFileSummaryPanel from "./AidpFileSummaryPanel";
import { AidpPdfNavigation, createPdfNavigation } from "./pdfNavigation";
import type { PdfNavigation } from "@/types/file";
import styles from "./AidpFileDetail.module.css";

const AidpPdfViewer = dynamic(
  () =>
    import("../knowledge-files/AidpPdfRenderer").then((module) => ({
      default: module.AidpPdfRenderer,
    })),
  { ssr: false }
);

interface AidpFileDetailViewProps {
  kdsId: string;
  file: AidpDocumentItem;
  canEdit: boolean;
  /** KB summary_enable; when false the summary tab is hidden and never queried. */
  summaryEnabled?: boolean;
  /** KB summary_preview; an explicit false shows the not-previewable state. */
  summaryPreview?: boolean;
  /** KB detail binding, passed to the chunk metadata editors. */
  binding?: AidpKbBindingInput | null;
  onBack: () => void;
}

/**
 * File detail for one ingested AIDP document.
 *
 * Release mode shows chunks at full width. POC mode adds an original preview
 * and, when configured for the knowledge base, a summary tab.
 */
const AidpFileDetailView: React.FC<AidpFileDetailViewProps> = ({
  kdsId,
  file,
  canEdit,
  summaryEnabled: kbSummaryEnabled = false,
  summaryPreview = false,
  binding,
  onBack,
}) => {
  const { aidpPocMode } = useDeployment();
  const filePreviewDisabled = useFilePreviewDisabled();
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [downloading, setDownloading] = useState(false);
  const [fullscreenOpen, setFullscreenOpen] = useState(false);
  // A KB with summaries enabled opens on the summary tab (UCD's first tab);
  // without summaries the chunk tab is the only implemented content tab.
  const [requestedTab, setRequestedTab] = useState<"summary" | "chunks">(
    "summary"
  );
  const previewEnabled = aidpPocMode && !filePreviewDisabled;
  const summaryEnabled = aidpPocMode && kbSummaryEnabled;
  const activeTab = summaryEnabled ? requestedTab : "chunks";
  const fileType = file.file_type?.toLowerCase();
  const wordEnabled =
    aidpPocMode &&
    (/\.docx?$/i.test(file.file_name) ||
      fileType === "doc" ||
      fileType === "docx" ||
      fileType === "application/msword" ||
      fileType ===
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document");
  // This view is keyed by knowledge base and file. Keep the reading position
  // across tab switches without keeping search results or edit drawers open.
  const [wordPosition, setWordPosition] = useState<WordChunkPosition>();
  const isPdf =
    !wordEnabled && (/\.pdf$/i.test(file.file_name) || fileType === "pdf");
  const navigation = useMemo<PdfNavigation | undefined>(
    () => (previewEnabled && isPdf ? createPdfNavigation() : undefined),
    [previewEnabled, isPdf]
  );

  const loadOriginal = useCallback(
    () => aidpKnowledgeService.downloadDoc(kdsId, file.file_uuid),
    [kdsId, file.file_uuid]
  );

  const previewProps = previewEnabled
    ? {
        open: true,
        source: "remote" as const,
        objectName: file.file_uuid,
        fileName: file.file_name,
        fileType: file.file_type,
        fileSize:
          typeof file.file_size === "string"
            ? Number(file.file_size)
            : file.file_size,
        previewUrl: aidpKnowledgeService.getPreviewUrl(kdsId, file.file_uuid),
        loadOriginal,
        pdfRenderer: AidpPdfViewer,
        rawStream: true,
        previewContext: "knowledgeBase" as const,
      }
    : null;

  const handleDownload = async () => {
    setDownloading(true);
    try {
      const response = await aidpKnowledgeService.downloadDoc(
        kdsId,
        file.file_uuid
      );
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      try {
        link.href = url;
        link.download = getAidpDownloadFilename(response.headers, file);
        document.body.appendChild(link);
        link.click();
      } finally {
        link.remove();
        URL.revokeObjectURL(url);
      }
    } catch (error) {
      log.error("Failed to download AIDP document", {
        kdsId,
        fileUuid: file.file_uuid,
        error,
      });
      message.error(
        getAidpErrorMessage(error, t, t("aidpKnowledge.downloadFailed"))
      );
    } finally {
      setDownloading(false);
    }
  };

  return (
    <ConfigProvider
      theme={{
        token: {
          colorPrimary: "#0067d1",
          borderRadius: 4,
          controlHeight: 32,
          fontFamily: '"HarmonyOS Sans SC", "Microsoft YaHei", sans-serif',
        },
      }}
    >
      <div className={styles.shell}>
        <div
          className={styles.split}
          data-preview={previewEnabled}
          data-word={wordEnabled}
        >
          <div className={styles.readerHeader}>
            <Button
              type="text"
              icon={<ArrowLeftOutlined />}
              onClick={onBack}
              aria-label={t("common.back")}
            />
            <span className={styles.fileName}>
              <AidpOverflowText>{file.file_name}</AidpOverflowText>
            </span>
            <Tooltip title={t("aidpKnowledge.download")}>
              <Button
                type="text"
                icon={<DownloadOutlined />}
                loading={downloading}
                onClick={() => void handleDownload()}
                aria-label={t("aidpKnowledge.download")}
              />
            </Tooltip>
            {previewProps && (
              <Tooltip title={t("aidpKnowledge.chunkFullscreenPreview")}>
                <Button
                  type="text"
                  icon={<ExpandOutlined />}
                  onClick={() => setFullscreenOpen(true)}
                  aria-label={t("aidpKnowledge.chunkFullscreenPreview")}
                />
              </Tooltip>
            )}
          </div>
          {previewProps && (
            <div className={styles.previewPane}>
              <div className={styles.readerContent}>
                {/* The preview keeps its own loading/error/format handling; inline
              mode only removes the drawer chrome so it fills this column. */}
                <AidpPdfNavigation.Provider value={navigation}>
                  <FilePreviewDrawer
                    {...previewProps}
                    presentation="inline"
                    onClose={() => undefined}
                  />
                </AidpPdfNavigation.Provider>
              </div>
            </div>
          )}
          <div className={styles.panelPane}>
            <div className={styles.tabRow} role="tablist">
              {summaryEnabled && (
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === "summary"}
                  className={`${styles.tab} ${
                    activeTab === "summary" ? styles.tabActive : ""
                  }`}
                  onClick={() => setRequestedTab("summary")}
                >
                  {t("aidpKnowledge.chunksTabSummary")}
                </button>
              )}
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "chunks"}
                className={`${styles.tab} ${
                  activeTab === "chunks" ? styles.tabActive : ""
                }`}
                onClick={() => setRequestedTab("chunks")}
              >
                {t("aidpKnowledge.chunksTab")}
              </button>
            </div>
            {activeTab === "summary" ? (
              <AidpFileSummaryPanel
                kdsId={kdsId}
                fileUuid={file.file_uuid}
                previewEnabled={summaryPreview}
              />
            ) : (
              <AidpSemanticChunksPanel
                navigation={navigation}
                word={
                  wordEnabled
                    ? { position: wordPosition, remember: setWordPosition }
                    : undefined
                }
                kdsId={kdsId}
                fileUuid={file.file_uuid}
                fileName={file.file_name}
                canEdit={canEdit}
                binding={binding}
              />
            )}
          </div>
        </div>

        {previewProps && fullscreenOpen && (
          <FilePreviewDrawer
            {...previewProps}
            presentation="fullscreen"
            onClose={() => setFullscreenOpen(false)}
          />
        )}
      </div>
    </ConfigProvider>
  );
};

export default AidpFileDetailView;
