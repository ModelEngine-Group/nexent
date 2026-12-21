// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Typography } from "antd";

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
          styles: {
            container: { overflowWrap: "anywhere", whiteSpace: "pre-wrap" },
          },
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
