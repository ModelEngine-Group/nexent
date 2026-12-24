// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Tag } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Can } from "@/components/permission/Can";
import ResourceTagAssignmentModal from "@/components/tag/ResourceTagAssignmentModal";
import ResourceTagChips from "@/components/tag/ResourceTagChips";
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
  const { data: libraries, loading: loadingLibraries } = useTagLibraries();
  const library = libraries?.find(
    ({ bucket_key }) => bucket_key === "default_resource"
  );
  const { data: definitions, loading: loadingDefinitions } = useTagDefinitions(
    library?.bucket_id ?? null
  );

  return (
    <div className="contents">
      <dt className="flex items-center gap-2 self-center text-[var(--color-text-secondary)]">
        <Tag size={15} className="shrink-0" aria-hidden />
        {t("document.table.header.tags")}
      </dt>
      <dd className="flex min-w-0 flex-wrap items-center gap-2">
        <Can
          permission="kb:edit"
          fallback={
            <ResourceTagChips
              resourceType="knowledge_base"
              resourceId={knowledgeBaseId}
            />
          }
        >
          <ResourceTagAssignmentModal
            open
            inline
            resourceType="knowledge_base"
            resourceId={knowledgeBaseId}
            definitions={definitions ?? []}
            definitionsLoading={loadingLibraries || loadingDefinitions}
            canEdit={!readOnly}
            onSaved={onChange}
          />
        </Can>
      </dd>
    </div>
  );
}
