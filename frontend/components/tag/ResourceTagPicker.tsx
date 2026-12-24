// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Button } from "antd";
import { useTranslation } from "react-i18next";
import {
  useResourceTagAssignment,
  type ResourceTagAssignmentOptions,
} from "@/hooks/useResourceTagAssignment";
import type { TagDefinition } from "@/types/tagManagement";
import TagPicker from "./TagPicker";
import TagSelectionPanel from "./TagSelectionPanel";

interface ResourceTagPickerProps extends ResourceTagAssignmentOptions {
  open: boolean;
  definitions: TagDefinition[];
  onManageDefinitions?: () => void;
  panelHeading?: { title: string; description: string };
  onClose?: () => void;
}

export default function ResourceTagPicker(props: ResourceTagPickerProps) {
  if (!props.open) return null;
  // Never carry optimistic state from one resource to another.
  const key = JSON.stringify([
    props.resourceType,
    props.resourceId,
    props.provider,
    props.knowledgeBaseId,
  ]);
  return <AssignmentSession key={key} {...props} />;
}

function AssignmentSession(props: ResourceTagPickerProps) {
  const { t } = useTranslation("common");
  const {
    definitions,
    canEdit,
    resourceType,
    panelHeading,
    onClose,
    onManageDefinitions,
  } = props;
  const { selected, assignments, save, saving, loading, error, refresh } =
    useResourceTagAssignment(props);
  if (panelHeading) {
    return (
      <TagSelectionPanel
        {...panelHeading}
        definitions={definitions}
        document={resourceType === "knowledge_document"}
        selected={selected}
        onChange={save}
        readOnly={!canEdit}
        disabled={saving}
        loading={loading}
        error={error ? t("tagManagement.message.assignmentsLoadFailed") : null}
        onRetry={refresh}
        onClose={onClose}
      />
    );
  }
  if (error) {
    return (
      <Button type="link" onClick={refresh}>
        {t("tagManagement.message.assignmentsLoadFailed")} ·{" "}
        {t("repository.common.retry")}
      </Button>
    );
  }
  return (
    <TagPicker
      definitions={definitions}
      value={Object.values(selected).flat()}
      assignments={assignments}
      loading={loading}
      readOnly={!canEdit}
      viewLabel={
        !canEdit && resourceType === "knowledge_base"
          ? t("knowledgeBase.action.viewTags")
          : undefined
      }
      saving={saving}
      onSelectionChange={save}
      onManageDefinitions={onManageDefinitions}
    />
  );
}
