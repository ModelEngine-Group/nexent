// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Badge, Button } from "antd";
import type { ButtonProps } from "antd";
import { FilterOutlined } from "@ant-design/icons";
import type { RefAttributes } from "react";

type TagFilterTriggerButtonProps = ButtonProps & {
  /** Total number of selected tag values across all predicates. */
  selectedCount: number;
  /** Popover open state, mirrored to aria-expanded for assistive tech. */
  open: boolean;
  /** Localized button label. */
  label: string;
} & RefAttributes<HTMLButtonElement>;

/**
 * Shared trigger button for grouped tag filter popovers. Turns primary while
 * predicates are active and renders the selected value count as an inverted
 * badge, matching the assignment modal's badge styling.
 *
 * Must stay props-transparent: Popover clones its child and injects the
 * anchoring ref plus trigger event handlers, so every unrecognized prop is
 * forwarded to the underlying Button untouched.
 */
export default function TagFilterTriggerButton({
  selectedCount,
  open,
  label,
  className,
  ...rest
}: TagFilterTriggerButtonProps) {
  return (
    <Button
      className={className}
      icon={<FilterOutlined aria-hidden />}
      aria-expanded={open}
      type={selectedCount > 0 ? "primary" : "default"}
      {...rest}
    >
      {label}
      {selectedCount > 0 && (
        <Badge
          count={selectedCount}
          overflowCount={99}
          color="#ffffff"
          className="[&_.ant-badge-count]:!text-blue-600"
        />
      )}
    </Button>
  );
}
