// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Typography } from "antd";

/** Keep link and table typography while exposing only clipped text on hover. */
export default function AidpOverflowText({ children }: { children: string }) {
  return (
    <Typography.Text
      ellipsis={{
        tooltip: {
          title: children,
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
