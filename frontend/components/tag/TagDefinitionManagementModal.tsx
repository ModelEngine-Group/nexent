// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Drawer, Modal } from "antd";
import { useTranslation } from "react-i18next";
import TagDefinitionManagementPanel from "./TagDefinitionManagementPanel";

interface TagDefinitionManagementModalProps {
  open: boolean;
  onClose: () => void;
  bucketId: number;
  bucketName: string;
  canManage: boolean;
  documentTags?: boolean;
}

export default function TagDefinitionManagementModal({
  open,
  onClose,
  bucketId,
  bucketName,
  canManage,
  documentTags = false,
}: TagDefinitionManagementModalProps) {
  const { t } = useTranslation("common");
  const content =
    open &&
    (bucketId > 0 ? (
      <TagDefinitionManagementPanel
        key={bucketId}
        bucketId={bucketId}
        canManage={canManage}
        onClose={documentTags ? onClose : undefined}
        stableTableHeight={!documentTags}
        cardLibrary={documentTags ? "knowledge_content" : undefined}
      />
    ) : (
      <div className="py-10 text-center text-sm text-[var(--color-text-secondary)]">
        {t("common.loading")}
      </div>
    ));
  if (documentTags) {
    return (
      <Drawer
        open={open}
        onClose={onClose}
        size="min(100vw, 560px)"
        zIndex={1200}
        destroyOnHidden
        aria-label={t("tagManagement.groupedFilter.documentTitle")}
        closable={bucketId > 0 ? false : { placement: "end" }}
        styles={{ body: { padding: 0 } }}
      >
        {content}
      </Drawer>
    );
  }
  return (
    <Modal
      title={`${t("tagManagement.title.definitionManagement")} - ${bucketName}`}
      open={open}
      onCancel={onClose}
      footer={null}
      width={1100}
      zIndex={1200}
      centered
      destroyOnHidden
    >
      {content}
    </Modal>
  );
}
