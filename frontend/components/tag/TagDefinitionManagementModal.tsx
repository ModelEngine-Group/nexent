// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Drawer } from "antd";
import { useTranslation } from "react-i18next";
import TagDefinitionManagementPanel from "./TagDefinitionManagementPanel";

interface TagDefinitionManagementModalProps {
  open: boolean;
  onClose: () => void;
  bucketId: number;
  capacity?: number;
  canManage: boolean;
  documentTags?: boolean;
}

export default function TagDefinitionManagementModal({
  open,
  onClose,
  bucketId,
  capacity,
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
        onClose={onClose}
        capacity={capacity}
        library={documentTags ? "knowledge_content" : "default_resource"}
      />
    ) : (
      <div className="py-10 text-center text-sm text-[var(--color-text-secondary)]">
        {t("common.loading")}
      </div>
    ));
  return (
    <Drawer
      open={open}
      onClose={onClose}
      size="min(100vw, 560px)"
      zIndex={1200}
      destroyOnHidden
      aria-label={t(
        documentTags
          ? "tagManagement.groupedFilter.documentTitle"
          : "tagManagement.title.definitionManagement"
      )}
      closable={bucketId > 0 ? false : { placement: "end" }}
      styles={{ body: { padding: 0 } }}
    >
      {content}
    </Drawer>
  );
}
