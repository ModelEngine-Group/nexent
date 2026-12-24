// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Button, ConfigProvider, Popover, Tag } from "antd";
import { Plus } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import TagSelectionPanel, {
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
  const chosen = new Set(value);
  const addLabel = (
    definition: TagDefinition | TagAssignmentValue,
    item: Pick<TagAssignmentValue, "value_id" | "display_value">
  ) => {
    if (!chosen.has(item.value_id) || labels.has(item.value_id)) return;
    const { definition_id, definition_key, definition_name, selection_mode } =
      definition;
    (selected[definition_id] ??= []).push(item.value_id);
    labels.set(
      item.value_id,
      selection_mode === "no_value" || !item.display_value
        ? getTagDefinitionDisplayName(definition_key, definition_name, t)
        : getTagValueDisplayName(definition_key, item.display_value, t)
    );
  };
  for (const def of definitions) {
    for (const item of def.values ?? []) addLabel(def, item);
  }
  // Preserve assignments even when a definition has been disabled.
  for (const item of assignments ?? []) addLabel(item, item);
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
            <TagSelectionPanel
              title={t("resourceCenter.tags")}
              definitions={definitions}
              selected={selected}
              readOnly={readOnly}
              disabled={saving}
              loading={loading}
              onClose={() => setOpen(false)}
              onChange={change}
            >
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
            </TagSelectionPanel>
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
