// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React from "react";
import { theme } from "antd";

interface SelectionActionBarProps {
  /** Already localized status line, e.g. "2 groups selected". */
  status: React.ReactNode;
  /**
   * Tint the capsule as "something destructive is armed". Driven by whether
   * the selection can be acted on, not by which action is offered, so the bar
   * stays neutral while the user is still ticking rows.
   */
  active?: boolean;
  /** Batch actions for the current selection. */
  actions?: React.ReactNode;
  /** Mode-level controls (clear selection, leave the mode). */
  extra?: React.ReactNode;
  className?: string;
}

/**
 * Action bar shared by the two batch-selection surfaces of the group tab: the
 * tree footer (move / delete groups) and the member panel (remove members).
 *
 * Both used to assemble their own layout, so the very same three controls
 * showed up as a default button, a danger button and a text button with
 * unrelated padding, and the two bars read as different components. This one
 * fixes the frame — tinted capsule, status on the left, selection actions in
 * the middle, mode controls behind a divider — and leaves only the buttons
 * themselves to differ.
 *
 * The divider is what keeps "act on the ticked rows" apart from "leave this
 * mode": without it a clear-selection icon button and a done button sit in the
 * same run as the destructive action and look like three equal peers.
 *
 * Button system shared by both callers — keep them in sync when editing
 * either bar. Everything inside the capsule is `size="small"` (the capsule is
 * a dense status strip, like the tree card header; page-level toolbars keep
 * the default control height), and only `type` carries the hierarchy:
 * - Selection actions: outlined buttons — `default` for non-destructive
 *   (move), `danger` for destructive (delete / remove).
 * - Mode controls behind the divider: `text` icon-only button for clear
 *   selection; leaving the mode is a `primary` "Done" button with a Check
 *   icon, the same form as the tree card header's Done, so every exit from
 *   batch mode looks identical. The tree footer itself carries no Done —
 *   its header already owns that single exit.
 */
export default function SelectionActionBar({
  status,
  active = false,
  actions,
  extra,
  className,
}: SelectionActionBarProps) {
  const { token } = theme.useToken();
  const dividerColor = active ? token.colorErrorBorder : token.colorSplit;
  return (
    <div
      className={`flex items-center gap-2 rounded-lg px-3 py-2 transition-colors ${
        className ?? ""
      }`}
      style={{
        backgroundColor: active ? token.colorErrorBg : token.colorFillQuaternary,
        // Inset ring rather than a border: the capsule keeps its metrics
        // whether or not it is armed.
        boxShadow: `inset 0 0 0 1px ${dividerColor}`,
      }}
    >
      <div
        className="min-w-0 flex-1 truncate text-xs"
        style={{ color: token.colorTextSecondary }}
      >
        {status}
      </div>
      {actions ? (
        <div className="flex shrink-0 items-center gap-1.5">{actions}</div>
      ) : null}
      {extra ? (
        <div
          className={`flex shrink-0 items-center gap-1 ${
            actions ? "pl-2" : ""
          }`}
          style={actions ? { borderLeft: `1px solid ${dividerColor}` } : undefined}
        >
          {extra}
        </div>
      ) : null}
    </div>
  );
}
