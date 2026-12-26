// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Spin } from "antd";

import type { AidpChunk } from "@/ext_components/aidp/shared/types/chunks";
import { deriveAidpImageFileId } from "@/ext_components/aidp/shared/utils/aidpChunkType";
import {
  useAidpChunkDetail,
  useAidpChunkImage,
} from "./hooks/useAidpFileChunks";
import styles from "./AidpSemanticChunks.module.css";

interface AidpChunkImageProps {
  kdsId: string;
  chunk: AidpChunk;
  thumbnail?: boolean;
}

export default function AidpChunkImage({
  kdsId,
  chunk,
  thumbnail = false,
}: AidpChunkImageProps) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(
    !thumbnail || typeof IntersectionObserver === "undefined"
  );
  useEffect(() => {
    if (visible || !ref.current) return;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) setVisible(true);
      },
      { rootMargin: "120px" }
    );
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [visible]);

  // Search hits omit file_url. Only resolve these when the card is in view.
  const listedFileId = deriveAidpImageFileId(chunk.file_url);
  const needsDetail = visible && thumbnail && !listedFileId;
  const detail = useAidpChunkDetail(kdsId, needsDetail ? chunk.chunk_id : null);
  const fileId = visible
    ? (listedFileId ?? deriveAidpImageFileId(detail.data?.file_url))
    : undefined;
  const { data: blob, isLoading } = useAidpChunkImage(kdsId, fileId);
  const [broken, setBroken] = useState<Blob>();
  const mountImage = useCallback(
    (node: HTMLImageElement | null) => {
      if (!node || !blob) return;
      const url = URL.createObjectURL(blob);
      node.src = url;
      return () => URL.revokeObjectURL(url);
    },
    [blob]
  );

  return (
    <div
      ref={ref}
      className={thumbnail ? styles.cardThumbnail : styles.detailImageWrap}
    >
      {!visible || isLoading || (needsDetail && detail.isLoading) ? (
        <div className={styles.detailImagePlaceholder}>
          <Spin size="small" />
        </div>
      ) : blob && broken !== blob ? (
        <img
          ref={mountImage}
          className={styles.detailImage}
          alt={t("aidpKnowledge.chunkImageAlt")}
          onError={() => setBroken(blob)}
        />
      ) : (
        <div className={styles.detailImageFallback}>
          {t("aidpKnowledge.chunkImageUnavailable")}
        </div>
      )}
    </div>
  );
}
