// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useState } from "react";
import { useTranslation } from "react-i18next";

import { Alert, Button, Tabs } from "antd";

import AidpGraphCanvasTab from "./AidpGraphCanvasTab";
import AidpGraphManagementTab from "./AidpGraphManagementTab";

interface AidpKnowledgeGraphTabProps {
  knowledgeBaseId: string;
  graphEnabled: boolean;
  canEdit: boolean;
  documentCount?: number | null;
  chunkCount?: number | null;
  knowledgeScope?: string | null;
  initialChunkId?: string | null;
  onUploadFiles?: () => void;
}

type GraphSubTab = "canvas" | "ordinary" | "terminology" | "mappings";

/**
 * Top-level "Knowledge graph" tab of the AIDP knowledge base detail page.
 *
 * The 2026-12-01 UCD promotes the three triple groups to sibling tabs instead
 * of nesting them under a single "triple management" tab. A disabled graph has
 * no canvas or writable triples, so the tab keeps its place but shows why
 * nothing can be loaded instead of issuing graph requests.
 */
const AidpKnowledgeGraphTab: React.FC<AidpKnowledgeGraphTabProps> = ({
  knowledgeBaseId,
  graphEnabled,
  canEdit,
  documentCount,
  chunkCount,
  knowledgeScope,
  initialChunkId,
  onUploadFiles,
}) => {
  const { t } = useTranslation();
  const [activeTab, setActiveTab] = useState<GraphSubTab>("canvas");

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

  const tripleTab = (
    type: "ordinary" | "terminology" | "mappings"
  ): React.ReactNode => (
    <AidpGraphManagementTab
      knowledgeBaseId={knowledgeBaseId}
      graphEnabled={graphEnabled}
      canEdit={canEdit}
      activeType={type}
    />
  );

  return (
    <section className="flex min-h-[400px] flex-1 shrink-0 flex-col bg-white">
      <Tabs
        activeKey={activeTab}
        onChange={(key) => setActiveTab(key as GraphSubTab)}
        destroyOnHidden
        items={[
          {
            key: "canvas",
            label: t("aidpKnowledge.graphSubTabCanvas"),
            children:
              documentCount === 0 ? (
                <section className="flex min-h-[520px] flex-col items-center justify-center gap-4 rounded border border-gray-200 bg-white px-6 text-center">
                  <div className="flex h-24 w-28 items-center justify-center rounded border border-dashed border-gray-300 text-4xl text-blue-400">
                    ▱
                  </div>
                  <p className="text-sm text-gray-500">
                    {t("aidpKnowledge.graphEmptyNoFiles")}
                  </p>
                  <div className="flex items-center gap-3">
                    <Button size="small" onClick={onUploadFiles}>
                      {t("aidpKnowledge.graphUploadFiles")}
                    </Button>
                    <Button
                      size="small"
                      onClick={() => setActiveTab("terminology")}
                    >
                      {t("aidpKnowledge.graphImportTriplesCreate")}
                    </Button>
                  </div>
                </section>
              ) : (
                <AidpGraphCanvasTab
                  knowledgeBaseId={knowledgeBaseId}
                  graphEnabled={graphEnabled}
                  documentCount={documentCount}
                  chunkCount={chunkCount}
                  knowledgeScope={knowledgeScope}
                  initialChunkId={initialChunkId}
                />
              ),
          },
          {
            key: "ordinary",
            label: t("aidpKnowledge.graphSubTabOrdinary"),
            children: tripleTab("ordinary"),
          },
          {
            key: "terminology",
            label: t("aidpKnowledge.graphSubTabTerminology"),
            children: tripleTab("terminology"),
          },
          {
            key: "mappings",
            label: t("aidpKnowledge.graphSubTabMappings"),
            children: tripleTab("mappings"),
          },
        ]}
      />
    </section>
  );
};

export default AidpKnowledgeGraphTab;
