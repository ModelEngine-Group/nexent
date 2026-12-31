// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useCallback, useMemo } from "react";
import { useTranslation } from "react-i18next";
import { Alert, Button, Drawer, Spin, Tooltip } from "antd";
import {
  CloseOutlined,
  DownloadOutlined,
  EditOutlined,
  LeftOutlined,
  RightOutlined,
} from "@ant-design/icons";

import type { AidpChunk } from "@/ext_components/aidp/shared/types/chunks";
import type { AidpOntologyMetadataField } from "@/ext_components/aidp/shared/types/ontology";
import { useAidpChunkDetail } from "./hooks/useAidpFileChunks";
import AidpChunkImage from "./AidpChunkImage";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import {
  isAidpChunkEditable,
  normalizeAidpChunkType,
} from "@/ext_components/aidp/shared/utils/aidpChunkType";
import AidpChunkTable from "./AidpChunkTable";
import { formatAidpDateTime } from "@/ext_components/aidp/shared/utils/aidpTime";
import { formatAidpMetadataValue } from "@/ext_components/aidp/shared/utils/aidpMetadataDate";
import styles from "./AidpSemanticChunks.module.css";

interface AidpChunkDetailDrawerProps {
  open: boolean;
  kdsId: string;
  chunkId: number | null;
  /** Chunks on the current page; they only drive previous/next navigation. */
  pageChunks: AidpChunk[];
  offset: number;
  canEdit: boolean;
  /** Metadata types let date fields render as dates instead of raw epochs. */
  metadataFields: AidpOntologyMetadataField[];
  onClose: () => void;
  onNavigate: (chunkId: number) => void;
  onEdit: (chunk: AidpChunk) => void;
}

/**
 * Read-only chunk detail in the same right-side drawer as the edit form.
 *
 * The drawer keeps the list mounted behind it. Only fields AIDP actually
 * returned are shown: `updated_at`, labels and entities have no source in the
 * chunk contract, so no placeholder is rendered for them.
 */
const AidpChunkDetailDrawer: React.FC<AidpChunkDetailDrawerProps> = ({
  open,
  kdsId,
  chunkId,
  pageChunks,
  offset,
  canEdit,
  metadataFields,
  onClose,
  onNavigate,
  onEdit,
}) => {
  const { t } = useTranslation();
  const detailQuery = useAidpChunkDetail(kdsId, open ? chunkId : null);
  const chunk = detailQuery.data;

  const position = useMemo(
    () => pageChunks.findIndex((item) => item.chunk_id === chunkId),
    [pageChunks, chunkId]
  );
  const sequence = position >= 0 ? offset + position + 1 : null;
  const previousChunk = position > 0 ? pageChunks[position - 1] : null;
  const nextChunk =
    position >= 0 && position < pageChunks.length - 1
      ? pageChunks[position + 1]
      : null;

  const metadataTypeByName = useMemo(
    () =>
      new Map(
        metadataFields.map((field) => [field.field_name, field.field_type])
      ),
    [metadataFields]
  );
  // Only the user-defined metadata is surfaced; AIDP's system metadata
  // (chapter/page_index/parent_chunk...) stays out of the page.
  const metadataEntries = useMemo(
    () =>
      Object.entries(chunk?.metadata_json ?? {}).flatMap(([key, value]) => {
        const formatted = formatAidpMetadataValue(
          value,
          metadataTypeByName.get(key)
        );
        return key.trim() && formatted ? [[key, formatted] as const] : [];
      }),
    [chunk?.metadata_json, metadataTypeByName]
  );
  // Ontology auto-tags arrive only on newer AIDP builds; absent means empty.
  const tags = chunk?.tag ?? [];
  const text = chunk?.chunk_text ?? "";
  const chunkType = normalizeAidpChunkType(chunk?.chunk_type);
  const editable = isAidpChunkEditable(chunk);

  // Export only the detail response, without adding fields the UI does not
  // have. The file name follows the chunk id so downloads remain distinguishable.
  const handleExport = useCallback(() => {
    if (!chunk) return;
    const blob = new Blob([JSON.stringify(chunk, null, 2)], {
      type: "application/json;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    try {
      link.href = url;
      link.download = `chunk-${chunk.chunk_id}.json`;
      document.body.appendChild(link);
      link.click();
    } finally {
      link.remove();
      URL.revokeObjectURL(url);
    }
  }, [chunk]);

  return (
    <Drawer
      open={open}
      onClose={onClose}
      size="min(960px, 50vw)"
      rootClassName={styles.chunkDrawer}
      closable={false}
      styles={{
        body: { padding: 0, display: "flex", flexDirection: "column" },
      }}
      mask={{ closable: true }}
    >
      {open && (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className={styles.drawerTitleRow}>
            <h2 className={styles.drawerTitle}>
              {sequence !== null
                ? `#${sequence}`
                : t("aidpKnowledge.chunkDetailTitle")}
            </h2>
            <div className="flex items-center gap-1">
              <Tooltip title={t("aidpKnowledge.chunkExportJson")}>
                <Button
                  type="text"
                  icon={<DownloadOutlined />}
                  aria-label={t("aidpKnowledge.chunkExportJson")}
                  disabled={!chunk}
                  onClick={handleExport}
                />
              </Tooltip>
              {canEdit && chunk && editable && (
                <Button
                  type="text"
                  icon={<EditOutlined />}
                  aria-label={t("aidpKnowledge.chunkEdit")}
                  onClick={() => onEdit(chunk)}
                />
              )}
              <Button
                type="text"
                aria-label={t("common.close")}
                icon={<CloseOutlined />}
                onClick={onClose}
              />
            </div>
          </div>

          {detailQuery.isError ? (
            <div className={styles.detailDrawerBody}>
              <Alert
                type="error"
                showIcon
                title={getAidpErrorMessage(
                  detailQuery.error,
                  t,
                  t("aidpKnowledge.chunkDetailLoadFailed")
                )}
                action={
                  <Button
                    size="small"
                    onClick={() => void detailQuery.refetch()}
                  >
                    {t("aidpKnowledge.chunksRetry")}
                  </Button>
                }
              />
            </div>
          ) : detailQuery.isPending ? (
            <div className={styles.detailDrawerBody}>
              <div className="flex min-h-[160px] items-center justify-center">
                <Spin />
              </div>
            </div>
          ) : (
            <div className={styles.detailDrawerBody}>
              <div className={styles.detailMetaGrid}>
                <div className={styles.detailMetaItem}>
                  <span className={styles.detailMetaLabel}>
                    {t("aidpKnowledge.chunkId")}
                  </span>
                  <span className={styles.detailMetaValue}>
                    {chunk?.chunk_id ?? t("aidpKnowledge.chunkUnknown")}
                  </span>
                </div>
                <div className={styles.detailMetaItem}>
                  <span className={styles.detailMetaLabel}>
                    {t("aidpKnowledge.chunkChars")}
                  </span>
                  <span className={styles.detailMetaValue}>{text.length}</span>
                </div>
                <div className={styles.detailMetaItem}>
                  <span className={styles.detailMetaLabel}>
                    {t("aidpKnowledge.chunkUpdatedAt")}
                  </span>
                  <span className={styles.detailMetaValue}>
                    {formatAidpDateTime(chunk?.updated_at)}
                  </span>
                </div>
              </div>

              {chunk && chunkType === "IMAGE" && (
                <AidpChunkImage kdsId={kdsId} chunk={chunk} />
              )}
              <AidpChunkTable text={text} enabled={chunkType === "TABLE"}>
                <div className={styles.detailTextBlock}>
                  {text || t("aidpKnowledge.chunkTextEmpty")}
                </div>
              </AidpChunkTable>

              <section className={styles.detailSection}>
                <h3 className={styles.detailSectionTitle}>
                  {metadataEntries.length > 0
                    ? t("aidpKnowledge.chunkMetadataCount", {
                        count: metadataEntries.length,
                      })
                    : t("aidpKnowledge.chunkMetadata")}
                </h3>
                {metadataEntries.length > 0 ? (
                  <div className={styles.metadataList}>
                    {metadataEntries.map(([key, value]) => (
                      <span key={key} className={styles.metadataTag}>
                        {key}: {value}
                      </span>
                    ))}
                  </div>
                ) : (
                  <div className={styles.detailMetaValue}>
                    {t("aidpKnowledge.chunkNoMetadata")}
                  </div>
                )}
              </section>

              {tags.length > 0 && (
                <section className={styles.detailSection}>
                  <h3 className={styles.detailSectionTitle}>
                    {t("aidpKnowledge.chunkTagsCount", {
                      count: tags.length,
                    })}
                  </h3>
                  <div className={styles.metadataList}>
                    {tags.map((tag) => (
                      <span key={tag} className={styles.metadataTag}>
                        {tag}
                      </span>
                    ))}
                  </div>
                </section>
              )}
            </div>
          )}

          <div className={styles.detailDrawerFooter}>
            <Tooltip title={t("aidpKnowledge.chunkPrevious")}>
              <Button
                className={styles.detailNavButton}
                icon={<LeftOutlined />}
                aria-label={t("aidpKnowledge.chunkPrevious")}
                disabled={!previousChunk}
                onClick={() =>
                  previousChunk && onNavigate(previousChunk.chunk_id)
                }
              />
            </Tooltip>
            <Tooltip title={t("aidpKnowledge.chunkNext")}>
              <Button
                className={styles.detailNavButton}
                icon={<RightOutlined />}
                aria-label={t("aidpKnowledge.chunkNext")}
                disabled={!nextChunk}
                onClick={() => nextChunk && onNavigate(nextChunk.chunk_id)}
              />
            </Tooltip>
          </div>
        </div>
      )}
    </Drawer>
  );
};

export default AidpChunkDetailDrawer;
