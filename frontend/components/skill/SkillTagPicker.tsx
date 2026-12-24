// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Button, ConfigProvider, Popover, Spin, Tag } from "antd";
import { Plus } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import TagSelectionPanel, {
  TagPanelHeader,
  type TagSelection,
} from "@/components/tag/TagSelectionPanel";
import {
  getTagDefinitionDisplayName,
  getTagValueDisplayName,
} from "@/lib/systemTagLabels";
import type { TagDefinition } from "@/types/tagManagement";

export default function SkillTagPicker({
  definitions,
  loading,
  value = [],
  onChange,
  id,
}: {
  definitions: TagDefinition[];
  loading: boolean;
  value?: number[];
  onChange?: (ids: number[]) => void;
  id?: string;
}) {
  const { t } = useTranslation("common");
  const { componentDisabled } = ConfigProvider.useConfig();
  const [open, setOpen] = useState(false);
  const selected: TagSelection = {};
  const labels = new Map<number, string>();
  for (const def of definitions) {
    for (const item of def.values ?? []) {
      if (!value.includes(item.value_id)) continue;
      (selected[def.definition_id] ??= []).push(item.value_id);
      labels.set(
        item.value_id,
        def.selection_mode === "no_value" || !item.display_value
          ? getTagDefinitionDisplayName(
              def.definition_key,
              def.definition_name,
              t
            )
          : getTagValueDisplayName(def.definition_key, item.display_value, t)
      );
    }
  }
  return (
    <div className="flex min-h-8 flex-wrap items-center gap-1.5">
      {value.map(
        (key) =>
          labels.has(key) && (
            <Tag
              key={key}
              color="blue"
              className="!m-0 !rounded-full !px-2.5 !leading-[22px]"
              closable={!componentDisabled && !loading}
              onClose={(event) => {
                event.preventDefault();
                onChange?.(value.filter((item) => item !== key));
              }}
            >
              {labels.get(key)}
            </Tag>
          )
      )}
      <Popover
        trigger="click"
        placement="bottomLeft"
        align={{ overflow: { adjustX: true, adjustY: true, shiftX: true, shiftY: true } }}
        open={open && !componentDisabled}
        onOpenChange={setOpen}
        destroyOnHidden
        styles={{ container: { padding: 0 } }}
        content={
          <div
            className="max-h-[80dvh] w-[min(480px,calc(100vw-32px))] overflow-y-auto"
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                event.stopPropagation();
                setOpen(false);
              }
            }}
          >
            <TagPanelHeader title={t("resourceCenter.tags")} />
            {loading ? (
              <div className="p-6 text-center">
                <Spin size="small" />
              </div>
            ) : (
              <TagSelectionPanel
                definitions={definitions}
                selected={selected}
                onChange={(next) => onChange?.(Object.values(next).flat())}
              />
            )}
          </div>
        }
      >
        <Button
          disabled={loading || componentDisabled}
          id={id}
          aria-label={t("tagManagement.action.addTags")}
          type="dashed"
          shape="round"
          size="small"
          icon={<Plus size={13} />}
          aria-expanded={open}
        >
          {t("tagManagement.action.addTags")}
        </Button>
      </Popover>
    </div>
  );
}
