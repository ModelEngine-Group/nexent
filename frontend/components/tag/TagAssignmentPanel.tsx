// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Alert, Button, Spin } from "antd";
import { useTranslation } from "react-i18next";
import type { TagDefinition } from "@/types/tagManagement";
import TagSelectionPanel, {
  TagPanelHeader,
  type TagSelection,
} from "./TagSelectionPanel";

interface TagAssignmentPanelProps {
  title: string;
  description: string;
  document: boolean;
  definitions: TagDefinition[];
  selected: TagSelection;
  onChange: (value: TagSelection) => void;
  canEdit: boolean;
  ready: boolean;
  loading: boolean;
  error?: string | null;
  onRetry: () => void;
  saving: boolean;
  onClose: () => void;
}

export default function TagAssignmentPanel({
  title,
  description,
  document,
  definitions,
  selected,
  onChange,
  canEdit,
  ready,
  loading,
  error,
  onRetry,
  saving,
  onClose,
}: TagAssignmentPanelProps) {
  const { t } = useTranslation("common");
  return (
    <section
      role="dialog"
      aria-label={title}
      className="max-h-[80dvh] w-[min(480px,calc(100vw-32px))] overflow-y-auto rounded-lg bg-background"
      onKeyDown={(event) => {
        if (event.key === "Escape" && !saving) {
          event.stopPropagation();
          onClose();
        }
      }}
    >
      <TagPanelHeader
        title={title}
        description={description}
        document={document}
      />
      {error ? (
        <Alert
          className="m-3"
          type="error"
          title={t("tagManagement.message.assignmentsLoadFailed")}
          action={
            <Button size="small" onClick={onRetry}>
              {t("repository.common.retry")}
            </Button>
          }
        />
      ) : loading ? (
        <div className="p-8 text-center">
          <Spin size="small" />
        </div>
      ) : (
        <TagSelectionPanel
          definitions={definitions}
          selected={selected}
          onChange={onChange}
          disabled={!ready || saving}
          readOnly={!canEdit}
        />
      )}
    </section>
  );
}
