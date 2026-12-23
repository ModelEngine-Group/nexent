// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export const GRAPH_UNKNOWN_COLOR = "#94A3B8";

export function graphNodeColor(type: string): string {
  switch (type) {
    case "entity":
      return "#6BB6F2";
    case "event":
      return "#F5C542";
    case "chunk":
    case "text":
    case "original_text":
      return "#9B6DFF";
    default:
      return GRAPH_UNKNOWN_COLOR;
  }
}
