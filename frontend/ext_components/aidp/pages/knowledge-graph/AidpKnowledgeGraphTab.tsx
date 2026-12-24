// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React from "react";
import { useTranslation } from "react-i18next";

import { Alert, Button } from "antd";

import AidpGraphCanvasTab from "./AidpGraphCanvasTab";

interface AidpKnowledgeGraphTabProps {
  knowledgeBaseId: string;
  graphEnabled: boolean;
  defaultHop: number;
  canEdit: boolean;
  documentCount?: number | null;
  chunkCount?: number | null;
  knowledgeScope?: string | null;
  initialChunkId?: string | null;
  onUploadFiles?: () => void;
}

const AidpKnowledgeGraphTab: React.FC<AidpKnowledgeGraphTabProps> = ({
  knowledgeBaseId,
  graphEnabled,
  defaultHop,
  canEdit,
  documentCount,
  chunkCount,
  knowledgeScope,
  initialChunkId,
  onUploadFiles,
}) => {
  const { t } = useTranslation();

  if (!graphEnabled) {
    return (
      <section className="flex min-h-[360px] flex-1 shrink-0 flex-col bg-white">
        <Alert
          type="info"
          showIcon
          title={t("aidpKnowledge.graphDisabledTitle")}
          description={t("aidpKnowledge.graphDisabledDescription")}
        />
      </section>
    );
  }

  return (
    <AidpGraphCanvasTab
      knowledgeBaseId={knowledgeBaseId}
      graphEnabled={graphEnabled}
      defaultHop={defaultHop}
      documentCount={documentCount}
      chunkCount={chunkCount}
      knowledgeScope={knowledgeScope}
      initialChunkId={initialChunkId}
      emptyActions={
        canEdit && (
          <div className="mt-3 flex items-center justify-center gap-3">
            <Button size="small" onClick={onUploadFiles}>
              {t("aidpKnowledge.graphUploadFiles")}
            </Button>
          </div>
        )
      }
    />
  );
};

export default AidpKnowledgeGraphTab;
