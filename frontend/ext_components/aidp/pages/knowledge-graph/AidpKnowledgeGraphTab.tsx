// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useState } from "react";
import { useTranslation } from "react-i18next";

import { Alert, Tabs } from "antd";

import AidpGraphCanvasTab from "./AidpGraphCanvasTab";
import AidpGraphManagementTab from "./AidpGraphManagementTab";

interface AidpKnowledgeGraphTabProps {
  knowledgeBaseId: string;
  graphEnabled: boolean;
  canEdit: boolean;
  documentCount?: number | null;
  chunkCount?: number | null;
  knowledgeScope?: string | null;
}

type GraphSubTab = "canvas" | "management";

/**
 * Top-level "Knowledge graph" tab of the AIDP knowledge base detail page.
 *
 * A disabled graph has no canvas or writable triples, so the tab keeps its
 * place but shows why nothing can be loaded instead of issuing graph requests.
 */
const AidpKnowledgeGraphTab: React.FC<AidpKnowledgeGraphTabProps> = ({
  knowledgeBaseId,
  graphEnabled,
  canEdit,
  documentCount,
  chunkCount,
  knowledgeScope,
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
            children: (
              <AidpGraphCanvasTab
                knowledgeBaseId={knowledgeBaseId}
                graphEnabled={graphEnabled}
                documentCount={documentCount}
                chunkCount={chunkCount}
                knowledgeScope={knowledgeScope}
              />
            ),
          },
          {
            key: "management",
            label: t("aidpKnowledge.graphSubTabManagement"),
            children: (
              <AidpGraphManagementTab
                knowledgeBaseId={knowledgeBaseId}
                graphEnabled={graphEnabled}
                canEdit={canEdit}
              />
            ),
          },
        ]}
      />
    </section>
  );
};

export default AidpKnowledgeGraphTab;
