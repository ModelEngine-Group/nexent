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
        stableTableHeight={!documentTags}
        documentTags={documentTags}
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
        title={
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span>{t("tagManagement.title.definitionManagement")}</span>
              <code className="rounded-md bg-[var(--color-fill)] px-1.5 py-0.5 text-xs font-normal text-[var(--color-text-secondary)]">
                knowledge_content
              </code>
            </div>
            <p className="mt-1 text-xs font-normal text-[var(--color-text-secondary)]">
              {t("tagManagement.documentDrawer.description")}
            </p>
          </div>
        }
        closable={{ placement: "end" }}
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
