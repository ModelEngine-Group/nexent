// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Button, Popover, Spin } from "antd";
import type { ButtonProps } from "antd";
import { useEffect, useState, type KeyboardEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import GroupedTagFilterPanel from "@/components/tag/GroupedTagFilterPanel";
import TagFilterTriggerButton from "@/components/tag/TagFilterTriggerButton";
import log from "@/lib/logger";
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
  /**
   * Resolves the per-value resource counts while the popover is open. The
   * panel hides the numbers while this is omitted or the request is in flight.
   */
  loadCounts?: (isCancelled: () => boolean) => Promise<Map<number, number>>;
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
  loadCounts,
  onOpenChange,
  className,
  ...rest
}: GroupedTagFilterProps) {
  const { t } = useTranslation("common");
  const [open, setOpen] = useState(false);
  const [counts, setCounts] = useState<Map<number, number> | null>(null);
  const selectedCount = value.reduce(
    (total, predicate) => total + predicate.value_ids.length,
    0
  );

  const changeOpen = (next: boolean) => {
    setOpen(next);
    // Counts are scoped to one open session so stale numbers never flash.
    if (!next) setCounts(null);
    onOpenChange?.(next);
  };

  useEffect(() => {
    if (!open || !loadCounts) return;
    let cancelled = false;
    loadCounts(() => cancelled)
      .then((next) => {
        if (!cancelled) setCounts(next);
      })
      .catch((failure) => {
        if (!cancelled) log.error("Tag filter counts failed", failure);
      });
    return () => {
      cancelled = true;
    };
  }, [open, loadCounts]);

  const closeOnEscape = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key === "Escape") changeOpen(false);
  };

  return (
    <Popover
      trigger="click"
      placement="bottomLeft"
      open={open}
      onOpenChange={changeOpen}
      styles={{ container: { padding: 0 } }}
      content={
        <div
          className="w-[440px] max-w-[calc(100vw-32px)]"
          onKeyDown={closeOnEscape}
        >
          <div className="px-3 pb-2 pt-3">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="font-semibold">{title}</h3>
              {titleExtra}
            </div>
            {description && (
              <p className="text-xs text-[var(--color-text-secondary)]">
                {description}
              </p>
            )}
          </div>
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
            <GroupedTagFilterPanel
              definitions={definitions}
              assignedTags={assignedTags}
              predicates={value}
              counts={counts}
              onChange={onChange}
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
