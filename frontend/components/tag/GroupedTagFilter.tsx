// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Button, Popover, Spin } from "antd";
import type { ButtonProps } from "antd";
import { useState, type KeyboardEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import TagSelectionPanel, { TagPanelHeader } from "./TagSelectionPanel";
import TagFilterTriggerButton from "@/components/tag/TagFilterTriggerButton";

import type {
  TagAssignmentValue,
  TagDefinition,
  TagResourcePredicate,
} from "@/types/tagManagement";

export type GroupedTagFilterProps = Omit<
  ButtonProps,
  "title" | "onChange" | "value" | "children" | "loading" | "onKeyDown"
> & {
  /** Tag definitions shown in the panel. Callers own loading them. */
  definitions: TagDefinition[];
  /** Selected predicates: OR within a definition, AND across definitions. */
  value: TagResourcePredicate[];
  onChange: (predicates: TagResourcePredicate[]) => void;
  /** Localized trigger button label. */
  label: string;
  /** Localized popover heading. */
  title: ReactNode;
  /** Optional node rendered beside the heading, e.g. the tag library key. */
  titleExtra?: ReactNode;
  /** Optional helper line rendered under the heading. */
  description?: ReactNode;
  /** Whether the definitions are still loading; shows a spinner instead of the panel. */
  loading?: boolean;
  /** Definitions load failure; shows a retry button instead of the panel. */
  error?: string | null;
  onRetry?: () => void;
  /** Tag values present on the visible resources; merged into the panel groups. */
  assignedTags?: TagAssignmentValue[];
  documentTags?: boolean;
  flatTags?: string[];
  /** Called after the popover opens or closes. */
  onOpenChange?: (open: boolean) => void;
};

/**
 * Shared "filter by tags" control: a count-badged trigger button opening a
 * popover with a titled header and a dimension/value panel. Unknown props are
 * forwarded to the trigger button, which must stay props-transparent because
 * Popover clones it to inject the anchoring ref and trigger events.
 */
export default function GroupedTagFilter({
  definitions,
  value,
  onChange,
  label,
  title,
  titleExtra,
  description,
  loading = false,
  error = null,
  onRetry,
  assignedTags,
  documentTags,
  flatTags,
  onOpenChange,
  className,
  ...rest
}: GroupedTagFilterProps) {
  const { t } = useTranslation("common");
  const [open, setOpen] = useState(false);
  const selectedCount = value.reduce(
    (total, predicate) => total + predicate.value_ids.length,
    0
  );

  const changeOpen = (next: boolean) => {
    setOpen(next);
    onOpenChange?.(next);
  };

  const closeOnEscape = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key === "Escape") changeOpen(false);
  };

  return (
    <Popover
      trigger="click"
      placement="bottomLeft"
      align={{ overflow: { adjustX: true, adjustY: true, shiftX: true, shiftY: true } }}
      open={open}
      onOpenChange={changeOpen}
      styles={{ container: { padding: 0 } }}
      content={
        <div
          className="max-h-[80dvh] w-[min(480px,calc(100vw-32px))] overflow-y-auto"
          onKeyDown={closeOnEscape}
        >
          <TagPanelHeader
            title={title}
            extra={titleExtra}
            document={documentTags}
            description={description}
          />
          {error ? (
            <div className="px-3 pb-3">
              <Button size="small" onClick={onRetry}>
                {t("repository.common.retry")}
              </Button>
            </div>
          ) : loading ? (
            <div className="flex justify-center p-3">
              <Spin size="small" />
            </div>
          ) : (
            <TagSelectionPanel
              filter
              flatTags={flatTags}
              definitions={definitions}
              assignedTags={assignedTags}
              selected={Object.fromEntries(
                value.map((item) => [item.definition_id, item.value_ids])
              )}
              onChange={(next) =>
                onChange(
                  Object.entries(next).map(([id, value_ids]) => ({
                    definition_id: Number(id),
                    value_ids,
                  }))
                )
              }
            />
          )}
        </div>
      }
    >
      <TagFilterTriggerButton
        className={className}
        open={open}
        label={label}
        selectedCount={selectedCount}
        onKeyDown={closeOnEscape}
        {...rest}
      />
    </Popover>
  );
}
