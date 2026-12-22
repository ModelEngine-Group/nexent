// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Typography } from "antd";

export const aidpTextTooltipStyles = {
  root: { maxWidth: "min(560px, calc(100vw - 32px))" },
  container: {
    maxHeight: "min(360px, 40vh)",
    overflowY: "auto",
    overflowWrap: "anywhere",
    whiteSpace: "pre-wrap",
    userSelect: "text",
    overscrollBehavior: "contain",
  },
} as const;

export const aidpTextColumn = {
  ellipsis: { showTitle: false },
  render: (value?: string | null) => (
    <AidpOverflowText>{value || "—"}</AidpOverflowText>
  ),
};

/** Keep link and table typography while exposing only clipped text on hover. */
export default function AidpOverflowText({
  children,
  focusable = false,
}: {
  children: string;
  focusable?: boolean;
}) {
  return (
    <Typography.Text
      tabIndex={focusable ? 0 : undefined}
      ellipsis={{
        tooltip: {
          title: children,
          trigger: focusable ? ["hover", "focus"] : "hover",
          styles: aidpTextTooltipStyles,
        },
      }}
      style={{
        maxWidth: "100%",
        font: "inherit",
        color: "inherit",
        verticalAlign: "bottom",
      }}
    >
      {children}
    </Typography.Text>
  );
}
