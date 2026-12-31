// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Button, Popover, theme } from "antd";
import type { ButtonProps } from "antd";
import {
  useState,
  type KeyboardEvent,
  type ReactNode,
  type RefAttributes,
} from "react";
import { FilterOutlined } from "@ant-design/icons";

import TagSelectionPanel from "./TagSelectionPanel";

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
  onOpenChange,
  className,
  ...rest
}: GroupedTagFilterProps) {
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
      align={{
        overflow: { adjustX: true, adjustY: true, shiftX: true, shiftY: true },
      }}
      open={open}
      onOpenChange={changeOpen}
      styles={{ container: { padding: 0 } }}
      content={
        <TagSelectionPanel
          title={title}
          extra={titleExtra}
          document={documentTags}
          description={description}
          loading={loading}
          error={error}
          onRetry={onRetry}
          onClose={() => changeOpen(false)}
          filter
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

type TagFilterTriggerButtonProps = ButtonProps & {
  /** Total number of selected tag values across all predicates. */
  selectedCount: number;
  /** Popover open state, mirrored to aria-expanded for assistive tech. */
  open: boolean;
  /** Localized button label. */
  label: string;
} & RefAttributes<HTMLButtonElement>;

/**
 * Shared trigger button for grouped tag filter popovers. Active state is a
 * light brand-filled button carrying a solid brand count pill, matching the
 * resource tag filter design.
 *
 * Must stay props-transparent: Popover clones its child and injects the
 * anchoring ref plus trigger event handlers, so every unrecognized prop is
 * forwarded to the underlying Button untouched.
 */
export function TagFilterTriggerButton({
  selectedCount,
  open,
  label,
  className,
  style,
  ...rest
}: TagFilterTriggerButtonProps) {
  const { token } = theme.useToken();
  const active = selectedCount > 0;
  return (
    <Button
      className={className}
      style={
        active ? { borderColor: token.colorPrimaryBorder, ...style } : style
      }
      icon={<FilterOutlined aria-hidden />}
      aria-expanded={open}
      color={active ? "primary" : "default"}
      variant={active ? "filled" : "outlined"}
      {...rest}
    >
      <span className="inline-flex items-center gap-1.5">
        {label}
        {active && (
          // Static pill on purpose: antd Badge animates count changes.
          <span
            className="inline-flex min-w-5 items-center justify-center rounded-full px-1.5 text-xs font-medium leading-5 tabular-nums"
            style={{
              backgroundColor: token.colorPrimary,
              color: token.colorTextLightSolid,
            }}
          >
            {selectedCount > 99 ? "99+" : selectedCount}
          </span>
        )}
      </span>
    </Button>
  );
}
