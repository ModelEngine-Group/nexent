// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React from "react";

import { WarningOutlined } from "@ant-design/icons";

interface AidpGraphMockNoticeProps {
  title: string;
  children?: React.ReactNode;
  /** Inline notes sit next to a control; the banner spans the graph tab. */
  compact?: boolean;
}

/**
 * Red mock capability marker.
 *
 * The graph adapter currently calls self-declared temporary AIDP paths and the
 * local mock supplies fields the real contract has not confirmed. Anything in
 * red is explicitly not evidence of a real AIDP integration.
 */
const AidpGraphMockNotice: React.FC<AidpGraphMockNoticeProps> = ({
  title,
  children,
  compact = false,
}) => {
  if (compact) {
    return (
      <span className="inline-flex items-start gap-1 rounded border border-red-200 bg-red-50 px-1.5 py-0.5 text-[11px] leading-4 text-red-600">
        <WarningOutlined className="mt-0.5 shrink-0" />
        <span>
          <span className="font-medium">{title}</span>
          {children ? <span className="ml-1">{children}</span> : null}
        </span>
      </span>
    );
  }

  return (
    <div className="rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-xs leading-5 text-red-700">
      <div className="flex items-start gap-2">
        <WarningOutlined className="mt-0.5 shrink-0 text-sm text-red-500" />
        <div className="min-w-0">
          <div className="font-semibold">{title}</div>
          {children ? <div className="mt-0.5">{children}</div> : null}
        </div>
      </div>
    </div>
  );
};

export default AidpGraphMockNotice;
