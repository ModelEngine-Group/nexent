// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React from "react";
import { Space, Tooltip, theme } from "antd";
import { QuestionCircleOutlined } from "@ant-design/icons";
import { AlertTriangle } from "lucide-react";

/** One "label / number / names" line of a delete impact summary. */
export interface ImpactLine {
  /** Stable identity of the line. */
  key: string;
  label: string;
  /** Counting rule, shown as a tooltip beside the label. */
  hint?: string;
  /** Already localized number with its unit, e.g. "2 个". */
  count: string;
  /** Names affected by this line; omitted when there are none to show. */
  detail?: string;
}

interface DeleteImpactSummaryProps {
  /** Lead-in sentence above the lines. */
  caption?: string;
  lines: ImpactLine[];
  /** States the impact in prose when it cannot be listed; replaces the lines. */
  note?: string;
  /** Undo warning, shown as the closing strip. */
  warning: string;
}

/**
 * Impact summary shared by the single-group and batch delete dialogs, so both
 * state what a delete takes along in the same place and the same words.
 *
 * The block is neutral on purpose: facts first (how many groups, how many
 * member bindings, who), each number set in a stronger weight than its label,
 * and one amber strip at the end for the undo warning. Red stays reserved for
 * the dialog title and the danger button, and a line that does not apply is
 * left out by the caller instead of being shown as a zero.
 */
export default function DeleteImpactSummary({
  caption,
  lines,
  note,
  warning,
}: DeleteImpactSummaryProps) {
  const { token } = theme.useToken();
  return (
    <div
      className="overflow-hidden rounded-lg"
      style={{
        backgroundColor: token.colorFillQuaternary,
        boxShadow: `inset 0 0 0 1px ${token.colorBorderSecondary}`,
      }}
    >
      {caption && (
        <p
          className="px-4 pt-2.5 text-body-2"
          style={{ color: token.colorTextSecondary }}
        >
          {caption}
        </p>
      )}
      {lines.length > 0 && (
        <dl className="grid px-4 pb-1 pt-1.5">
          {lines.map((line, index) => (
            <div
              key={line.key}
              className="grid grid-cols-[minmax(5.5rem,max-content)_auto_1fr] items-baseline gap-x-3 py-1.5 text-body-2 max-sm:grid-cols-[1fr_auto]"
              style={
                index === 0
                  ? undefined
                  : { borderTop: `1px solid ${token.colorSplit}` }
              }
            >
              <dt
                className="flex items-center gap-1 text-body-2"
                style={{ color: token.colorTextSecondary }}
              >
                {line.label}
                {line.hint && (
                  <Tooltip title={line.hint}>
                    <QuestionCircleOutlined
                      className="text-body-1"
                      style={{ color: token.colorTextTertiary }}
                      role="img"
                      aria-label={line.hint}
                      tabIndex={0}
                    />
                  </Tooltip>
                )}
              </dt>
              <dd className="text-body-2 font-semibold tabular-nums">
                {line.count}
              </dd>
              {line.detail && (
                <dd
                  className="text-body-2 max-sm:col-span-2"
                  style={{ color: token.colorTextSecondary }}
                >
                  {line.detail}
                </dd>
              )}
            </div>
          ))}
        </dl>
      )}
      {note && <p className="px-4 py-3 text-body-2">{note}</p>}
      <p
        className="flex items-center gap-1.5 px-4 py-1.5 text-body-2 font-medium"
        style={{
          backgroundColor: token.colorWarningBg,
          borderTop: `1px solid ${token.colorWarningBorder}`,
          color: token.colorText,
        }}
      >
        <AlertTriangle
          className="h-3.5 w-3.5 shrink-0"
          style={{ color: token.colorWarning }}
          aria-hidden="true"
        />
        {warning}
      </p>
    </div>
  );
}

/**
 * Title of a destructive dialog: warning glyph plus the title in the theme
 * error color. Used by both group delete dialogs so the header never drifts.
 */
export function DangerModalTitle({ children }: { children: React.ReactNode }) {
  const { token } = theme.useToken();
  return (
    <Space style={{ color: token.colorError }}>
      <AlertTriangle className="h-5 w-5" />
      <span>{children}</span>
    </Space>
  );
}
