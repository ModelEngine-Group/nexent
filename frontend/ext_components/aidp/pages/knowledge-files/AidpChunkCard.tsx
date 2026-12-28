// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useLayoutEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button, Checkbox, Tooltip } from "antd";
import {
  DeleteOutlined,
  EditOutlined,
  ExportOutlined,
} from "@ant-design/icons";

import { aidpTextTooltipProps } from "@/ext_components/aidp/shared/components/AidpOverflowText";
import type { AidpChunk } from "@/ext_components/aidp/shared/types/chunks";
import type { AidpOntologyMetadataField } from "@/ext_components/aidp/shared/types/ontology";
import {
  isAidpChunkEditable,
  normalizeAidpChunkType,
} from "@/ext_components/aidp/shared/utils/aidpChunkType";
import { formatAidpMetadataValue } from "@/ext_components/aidp/shared/utils/aidpMetadataDate";
import AidpChunkImage from "./AidpChunkImage";
import AidpChunkTable from "./AidpChunkTable";
import styles from "./AidpSemanticChunks.module.css";

interface AidpChunkCardProps {
  kdsId: string;
  chunk: AidpChunk;
  /** One-based position across the whole file, shown with a human-readable label. */
  index: number;
  selected: boolean;
  current?: boolean;
  canEdit: boolean;
  onSelectChange: (selected: boolean) => void;
  onOpen: () => void;
  onEdit: () => void;
  onDelete: () => void;
  /** True when the KB is bound to an ontology domain (metadata is editable). */
  metadataEnabled: boolean;
  /** Metadata types let date fields render as dates instead of raw epochs. */
  metadataFields: AidpOntologyMetadataField[];
  onExportMetadata: () => void;
}

/**
 * One semantic chunk summary. Every displayed value comes from AIDP; a field
 * the response omitted is simply not rendered.
 */
const AidpChunkCard: React.FC<AidpChunkCardProps> = ({
  kdsId,
  chunk,
  index,
  selected,
  current,
  canEdit,
  onSelectChange,
  onOpen,
  onEdit,
  onDelete,
  metadataEnabled,
  metadataFields,
  onExportMetadata,
}) => {
  const { t } = useTranslation();
  const text = chunk.chunk_text;
  const textRef = useRef<HTMLDivElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [textOverflowing, setTextOverflowing] = useState(false);
  const editable = isAidpChunkEditable(chunk);
  const chunkType = normalizeAidpChunkType(chunk.chunk_type);
  // Ontology auto-tags arrive only on newer AIDP builds; absent means empty.
  const tags = chunk.tag ?? [];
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
      Object.entries(chunk.metadata_json ?? {}).flatMap(([key, value]) => {
        const formatted = formatAidpMetadataValue(
          value,
          metadataTypeByName.get(key)
        );
        return key.trim() && formatted ? [[key, formatted] as const] : [];
      }),
    [chunk.metadata_json, metadataTypeByName]
  );

  // Show the expand control only while the clamped preview actually hides
  // text. The length fallback covers browsers that do not expose a useful
  // scrollHeight for line-clamped boxes.
  useLayoutEffect(() => {
    if (expanded) return;
    const element = textRef.current;
    if (!element) {
      setTextOverflowing(false);
      return;
    }
    const check = () => {
      setTextOverflowing(
        element.scrollHeight > element.clientHeight + 1 || text.length > 180
      );
    };
    check();
    const observer = new ResizeObserver(check);
    observer.observe(element);
    return () => observer.disconnect();
  }, [expanded, text, chunkType]);

  return (
    <div
      className={`${styles.card} ${selected ? styles.cardSelected : ""}`}
      data-chunk-id={chunk.chunk_id}
      aria-current={current || undefined}
    >
      {canEdit && (
        <span className="pt-0.5">
          <Checkbox
            checked={selected}
            onChange={(event) => onSelectChange(event.target.checked)}
            aria-label={t("aidpKnowledge.chunkSelectOne", {
              index,
            })}
          />
        </span>
      )}
      <div className={styles.cardBody}>
        <div
          className={styles.cardOpenButton}
          role="button"
          tabIndex={0}
          aria-label={t("aidpKnowledge.chunkView")}
          onClick={onOpen}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              onOpen();
            }
          }}
        >
          <span className={styles.cardMetaRow}>
            <span className={styles.cardIndex}>
              {t("aidpKnowledge.chunkSequence", { index })}
            </span>
            <span className={styles.cardMeta}>
              {t("aidpKnowledge.chunkId")}: {chunk.chunk_id}
            </span>
            <span className={styles.cardMeta}>
              {t("aidpKnowledge.chunkChars")}: {text.length}
            </span>
            {chunkType && (
              <span className={styles.cardTypeBadge}>{chunkType}</span>
            )}
          </span>
          <div
            className={chunkType === "IMAGE" ? styles.cardImageRow : undefined}
          >
            {chunkType === "IMAGE" && (
              <AidpChunkImage kdsId={kdsId} chunk={chunk} thumbnail />
            )}
            <AidpChunkTable text={text} enabled={chunkType === "TABLE"}>
              <div
                ref={textRef}
                className={`${styles.cardText} ${
                  expanded ? styles.cardTextExpanded : ""
                }`}
              >
                {text || t("aidpKnowledge.chunkTextEmpty")}
              </div>
            </AidpChunkTable>
          </div>
        </div>
        {textOverflowing && (
          <button
            type="button"
            className={styles.cardExpandButton}
            onClick={() => setExpanded((value) => !value)}
          >
            {expanded
              ? t("aidpKnowledge.chunkCollapse")
              : t("aidpKnowledge.chunkExpand")}
          </button>
        )}
        {tags.length > 0 && (
          <div className={styles.cardMetadataRow}>
            <span className={styles.cardMetadataLabel}>
              {t("aidpKnowledge.chunkTags")}
            </span>
            {tags.map((tag) => (
              <Tooltip
                key={tag}
                {...aidpTextTooltipProps}
                mouseEnterDelay={0.25}
                title={tag}
              >
                <span className={styles.cardMetadataTag}>{tag}</span>
              </Tooltip>
            ))}
          </div>
        )}
        {metadataEntries.length > 0 && (
          <div className={styles.cardMetadataRow}>
            <span className={styles.cardMetadataLabel}>
              {t("aidpKnowledge.chunkMetadata")}
            </span>
            {metadataEntries.map(([key, value]) => (
              <Tooltip
                key={key}
                {...aidpTextTooltipProps}
                mouseEnterDelay={0.25}
                title={`${key}: ${value}`}
              >
                <span className={styles.cardMetadataTag}>
                  {key}: {value}
                </span>
              </Tooltip>
            ))}
          </div>
        )}
      </div>
      <div className={styles.cardActions}>
        {metadataEnabled && (
          <Tooltip title={t("aidpKnowledge.chunkExportMetadata")}>
            <Button
              type="text"
              size="small"
              aria-label={t("aidpKnowledge.chunkExportMetadata")}
              icon={<ExportOutlined />}
              onClick={onExportMetadata}
            />
          </Tooltip>
        )}
        {canEdit && (
          <>
            {editable && (
              <Tooltip title={t("aidpKnowledge.chunkEdit")}>
                <Button
                  type="text"
                  size="small"
                  aria-label={t("aidpKnowledge.chunkEdit")}
                  icon={<EditOutlined />}
                  onClick={onEdit}
                />
              </Tooltip>
            )}
            <Tooltip title={t("aidpKnowledge.chunkDelete")}>
              <Button
                type="text"
                size="small"
                danger
                aria-label={t("aidpKnowledge.chunkDelete")}
                icon={<DeleteOutlined />}
                onClick={onDelete}
              />
            </Tooltip>
          </>
        )}
      </div>
    </div>
  );
};

export default AidpChunkCard;
