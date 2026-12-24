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
import type { TagDefinition, TagAssignmentValue } from "@/types/tagManagement";

export default function TagPicker({
  definitions,
  loading,
  value = [],
  onChange,
  id,
  readOnly,
  viewLabel,
  saving,
  assignments,
  onSelectionChange,
  onManageDefinitions,
}: {
  definitions: TagDefinition[];
  loading: boolean;
  value?: number[];
  onChange?: (ids: number[]) => void;
  id?: string;
  readOnly?: boolean;
  viewLabel?: string;
  saving?: boolean;
  assignments?: TagAssignmentValue[];
  onSelectionChange?: (selection: TagSelection) => void;
  onManageDefinitions?: () => void;
}) {
  const { t } = useTranslation("common");
  const { componentDisabled } = ConfigProvider.useConfig();
  const [open, setOpen] = useState(false);
  const selected: TagSelection = {};
  const labels = new Map<number, string>();
  const disabled = componentDisabled || readOnly || saving || loading;
  for (const item of assignments ?? []) {
    if (!value.includes(item.value_id)) continue;
    labels.set(
      item.value_id,
      item.selection_mode === "no_value" || !item.display_value
        ? getTagDefinitionDisplayName(
            item.definition_key,
            item.definition_name,
            t
          )
        : getTagValueDisplayName(item.definition_key, item.display_value, t)
    );
    (selected[item.definition_id] ??= []).push(item.value_id);
  }
  for (const def of definitions) {
    for (const item of def.values ?? []) {
      if (!value.includes(item.value_id) || labels.has(item.value_id)) continue;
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
  const change = (next: TagSelection) => {
    if (disabled) return;
    if (onSelectionChange) onSelectionChange(next);
    else onChange?.(Object.values(next).flat());
  };
  return (
    <div className="flex min-h-8 flex-wrap items-center gap-1.5">
      {value.map(
        (key) =>
          labels.has(key) && (
            <Tag
              key={key}
              color="blue"
              className="!m-0 !rounded-full !px-2.5 !leading-[22px]"
              closable={!disabled}
              onClose={(event) => {
                event.preventDefault();
                change(
                  Object.fromEntries(
                    Object.entries(selected).map(([group, ids]) => [
                      group,
                      ids.filter((item) => item !== key),
                    ])
                  )
                );
              }}
            >
              {labels.get(key)}
            </Tag>
          )
      )}
      {readOnly && !viewLabel ? (
        !value.length && "—"
      ) : (
        <Popover
          trigger="click"
          placement="bottomLeft"
          align={{
            overflow: {
              adjustX: true,
              adjustY: true,
              shiftX: true,
              shiftY: true,
            },
          }}
          open={open && !componentDisabled}
          onOpenChange={setOpen}
          destroyOnHidden
          styles={{ container: { padding: 0 } }}
          content={
            <div
              role="dialog"
              aria-label={t("resourceCenter.tags")}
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
                  readOnly={readOnly}
                  disabled={saving}
                  onChange={change}
                />
              )}
              {onManageDefinitions && (
                <Button
                  type="link"
                  size="small"
                  className="m-2"
                  onClick={() => {
                    setOpen(false);
                    onManageDefinitions();
                  }}
                >
                  {t("tagManagement.action.manageDefinitions")}
                </Button>
              )}
            </div>
          }
        >
          <Button
            disabled={loading || componentDisabled || saving}
            id={id}
            aria-label={viewLabel ?? t("tagManagement.action.addTags")}
            type="dashed"
            shape="round"
            size="small"
            icon={readOnly ? undefined : <Plus size={13} />}
            aria-expanded={open}
          >
            {viewLabel ?? t("tagManagement.action.addTags")}
          </Button>
        </Popover>
      )}
    </div>
  );
}
