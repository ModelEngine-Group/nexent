// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/**
 * Chart palette from the UI specification, in category order. The graph uses it
 * for whichever categorical dimension the user chooses (community, node type or
 * a dynamic property); the palette order is stable so category identity does
 * not change between renders.
 */
export const GRAPH_PALETTE = [
  "#2070F3",
  "#62B42E",
  "#715AFB",
  "#2CB8C9",
  "#F69E39",
  "#5CA2E9",
  "#BF68FA",
  "#09AA71",
] as const;

export const GRAPH_UNKNOWN_COLOR = "#94A3B8";

export const colorForIndex = (index: number): string =>
  GRAPH_PALETTE[Math.abs(index) % GRAPH_PALETTE.length];

export interface GraphLegendItem {
  key: string;
  label: string;
  color: string;
}

// Use the existing canvas colors for the statistics legend as well.
export function graphNodeColor(type: string): string {
  switch (type) {
    case "entity":
      return GRAPH_PALETTE[5];
    case "event":
      return "#F5C542";
    case "text":
    case "original_text":
      return "#9B6DFF";
    default:
      return GRAPH_UNKNOWN_COLOR;
  }
}
