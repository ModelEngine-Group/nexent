// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import { Button, Popover } from "antd";
import { Plus, Tag } from "lucide-react";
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
  const [assignmentOpen, setAssignmentOpen] = useState(false);
  const [revision, setRevision] = useState(0);
  const enabled = assignmentOpen;
  const { data: libraries, loading: loadingLibraries } = useTagLibraries({
    enabled,
  });
  const library = libraries?.find(
    ({ bucket_key }) => bucket_key === "default_resource"
  );
  const { data: definitions, loading: loadingDefinitions } = useTagDefinitions(
    library?.bucket_id ?? null,
    { enabled }
  );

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
          <Popover
            trigger="click"
            placement="bottomLeft"
            align={{ overflow: { adjustX: true, adjustY: true, shiftX: true, shiftY: true } }}
            open={assignmentOpen}
            onOpenChange={setAssignmentOpen}
            destroyOnHidden
            styles={{ container: { padding: 0 } }}
            content={
              <>
                {assignmentOpen && (
                  <ResourceTagAssignmentModal
                    open
                    onClose={() => setAssignmentOpen(false)}
                    resourceType="knowledge_base"
                    resourceId={knowledgeBaseId}
                    definitions={definitions ?? []}
                    definitionsLoading={loadingLibraries || loadingDefinitions}
                    canEdit={!readOnly}
                    panelHeading={{
                      title: t("tagManagement.assignmentPanel.knowledgeBase"),
                      description: t(
                        "tagManagement.assignmentPanel.resourceHint"
                      ),
                    }}
                    onSaved={() => {
                      setRevision((value) => value + 1);
                      onChange?.();
                    }}
                  />
                )}
              </>
            }
          >
            <Button
              size="small"
              type="dashed"
              className="!rounded-full"
              aria-haspopup="dialog"
              aria-expanded={assignmentOpen}
              icon={readOnly ? undefined : <Plus size={14} aria-hidden />}
            >
              {t(
                readOnly
                  ? "knowledgeBase.action.viewTags"
                  : "tagManagement.action.addTags"
              )}
            </Button>
          </Popover>
        </Can>
      </dd>
    </div>
  );
}
