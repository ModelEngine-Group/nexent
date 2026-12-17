// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/**
 * Table column widths derived from the header label, so a header never wraps
 * on its own line. Ant Design compresses columns when their widths exceed the
 * container; pairing a floor per column with scroll.x keeps every label whole.
 */

/** Body font size the header labels are rendered at, in px. */
const HEADER_FONT_SIZE = 14;
/** Average advance of a Latin character at the header size, in px. */
const LATIN_CHAR_WIDTH = 8;
/** Horizontal cell padding of an Ant Design table cell, in px. */
const CELL_PADDING = 32;
/** First code point of the CJK radicals block; wider glyphs count as full-width. */
const WIDE_CHAR_START = 0x2e80;

/** Approximate rendered width of a header label, in px. */
export function headerLabelWidth(label: string): number {
  let width = 0;
  for (const char of label) {
    width +=
      (char.codePointAt(0) ?? 0) >= WIDE_CHAR_START
        ? HEADER_FONT_SIZE
        : LATIN_CHAR_WIDTH;
  }
  return Math.ceil(width);
}

/**
 * Column width that keeps the header on one line: the label plus the cell
 * padding, never below the width the cell content needs.
 */
export function headerColumnWidth(label: string, contentWidth = 0): number {
  return Math.max(contentWidth, headerLabelWidth(label) + CELL_PADDING);
}
