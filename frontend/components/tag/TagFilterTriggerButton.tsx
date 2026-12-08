// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Badge, Button } from "antd";
import { FilterOutlined } from "@ant-design/icons";

interface TagFilterTriggerButtonProps {
  /** Total number of selected tag values across all predicates. */
  selectedCount: number;
  /** Popover open state, mirrored to aria-expanded for assistive tech. */
  open: boolean;
  /** Localized button label. */
  label: string;
  className?: string;
  onClick?: React.MouseEventHandler<HTMLElement>;
  onKeyDown?: React.KeyboardEventHandler<HTMLButtonElement>;
}

/**
 * Shared trigger button for grouped tag filter popovers. Turns primary while
 * predicates are active and renders the selected value count as an inverted
 * badge, matching the assignment modal's badge styling.
 */
export default function TagFilterTriggerButton({
  selectedCount,
  open,
  label,
  className,
  onClick,
  onKeyDown,
}: TagFilterTriggerButtonProps) {
  return (
    <Button
      className={className}
      icon={<FilterOutlined aria-hidden />}
      aria-expanded={open}
      type={selectedCount > 0 ? "primary" : "default"}
      onClick={onClick}
      onKeyDown={onKeyDown}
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
