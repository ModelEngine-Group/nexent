// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import { Button } from "antd";
import { Plus, Tag } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Can } from "@/components/permission/Can";
import ResourceTagAssignmentModal from "@/components/tag/ResourceTagAssignmentModal";
import ResourceTagChips from "@/components/tag/ResourceTagChips";
import TagDefinitionManagementModal from "@/components/tag/TagDefinitionManagementModal";
import { useTagDefinitions, useTagLibraries } from "@/hooks/useTagManagement";

interface KnowledgeBaseDetailTagsProps {
  knowledgeBaseId: string;
  readOnly: boolean;
  onChange?: () => void;
}

export default function KnowledgeBaseDetailTags({
  knowledgeBaseId,
  readOnly,
  onChange,
}: KnowledgeBaseDetailTagsProps) {
  const { t } = useTranslation("common");
  const [assignmentOpen, setAssignmentOpen] = useState(false);
  const [managementOpen, setManagementOpen] = useState(false);
  const [revision, setRevision] = useState(0);
  const enabled = assignmentOpen || managementOpen;
  const { data: libraries, loading: loadingLibraries } = useTagLibraries({
    enabled,
  });
  const library = libraries?.find(
    ({ bucket_key }) => bucket_key === "default_resource"
  );
  const {
    data: definitions,
    loading: loadingDefinitions,
    refresh,
  } = useTagDefinitions(library?.bucket_id ?? null, { enabled });

  return (
    <div className="contents">
      <dt className="flex items-center gap-2 self-center text-[var(--color-text-secondary)]">
        <Tag size={15} className="shrink-0" aria-hidden />
        {t("document.table.header.tags")}
      </dt>
      <dd className="flex min-w-0 flex-wrap items-center gap-2">
        <ResourceTagChips
          key={revision}
          resourceType="knowledge_base"
          resourceId={knowledgeBaseId}
          className="max-w-full"
          tagClassName="!m-0 !rounded-full !border-[var(--palette-brand-10)] !bg-[var(--color-select)] !px-2.5 !text-[var(--color-brand)]"
        />
        <Can permission="kb:update">
          <Button
            size="small"
            type="dashed"
            className="!rounded-full"
            icon={readOnly ? undefined : <Plus size={14} aria-hidden />}
            onClick={() => setAssignmentOpen(true)}
          >
            {t(
              readOnly
                ? "knowledgeBase.action.viewTags"
                : "tagManagement.action.addTags"
            )}
          </Button>
        </Can>
        {assignmentOpen && (
          <ResourceTagAssignmentModal
            open
            onClose={() => setAssignmentOpen(false)}
            resourceType="knowledge_base"
            resourceId={knowledgeBaseId}
            definitions={definitions ?? []}
            definitionsLoading={loadingLibraries || loadingDefinitions}
            canEdit={!readOnly}
            onManageDefinitions={
              readOnly ? undefined : () => setManagementOpen(true)
            }
            onSaved={() => {
              setRevision((value) => value + 1);
              onChange?.();
            }}
          />
        )}
        {managementOpen && library && !readOnly && (
          <TagDefinitionManagementModal
            open
            onClose={() => {
              setManagementOpen(false);
              void refresh();
            }}
            bucketId={library.bucket_id}
            bucketName={library.bucket_name}
            canManage
          />
        )}
      </dd>
    </div>
  );
}
