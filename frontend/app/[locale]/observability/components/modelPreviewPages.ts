// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { recoverTableNewlines } from "./TrajectoryMarkdown";

export const MODEL_PAGE_ROWS = 200;
export const MODEL_PAGE_TEXT = 128 * 1024;

export interface PreviewRow {
  key: string;
  label: string;
  kind: "markdown" | "json" | "plain";
  text: string;
  nonTextParts?: number;
  toolCalls?: number;
}

export interface SourceRow extends PreviewRow {
  complete: boolean;
}

interface TextRun {
  text: string;
  tableHeader?: string;
  tableRows?: number;
  plain?: boolean;
}

function isDelimiter(line: string) {
  return line
    .trim()
    .replace(/^\||\|$/g, "")
    .split("|")
    .every((cell) => /^:?-+:?$/.test(cell.trim()));
}

// All table rows except the last line of an open field have a known end.
// A repeated header on a display-page boundary keeps its continuation a GFM table.
function* markdownRuns(text: string, complete: boolean): Generator<TextRun> {
  if (!text.includes("|")) {
    yield { text };
    return;
  }
  if (!/[\n\r]/.test(text) && text.includes("\\n")) {
    // Huge historical tables must not run the full GFM parser on every
    // accumulated prefix. Explicit, consistently framed rows can be paged
    // first; the normal Markdown renderer parses only the selected page.
    const simple = text.replace(
      /`[^`]*`|(?<=(?<!\\)\|)(?:\\r\\n|\\n)(?=\||$)/g,
      (token) => (token.startsWith("`") ? token : "\n")
    );
    const probe = simple.split("\n");
    const known = complete ? probe : probe.slice(0, -1);
    const width = (line: string) =>
      line.match(/(?<!\\)(?:\\\\)*\|/g)?.length ?? 0;
    if (known.at(-1) === "") known.pop();
    const pipes =
      known.length >= 2 && isDelimiter(known[1]) ? width(known[1]) : 0;
    if (
      pipes >= 2 &&
      known.every(
        (line) =>
          line.startsWith("|") && line.endsWith("|") && width(line) === pipes
      )
    ) {
      text = complete ? simple : known.join("\n") + "\n";
    } else if (text.length <= MODEL_PAGE_TEXT) {
      const recovered = recoverTableNewlines(text);
      if (recovered !== text || complete) text = recovered;
      else if (text.trimStart().startsWith("|")) return;
    } else {
      // Keep irregular encoded content literal until a bounded slice is shown.
      yield { text, plain: true };
      return;
    }
  }
  const lines = text.match(/[^\n\r]*(?:\r\n|\n|\r)|[^\n\r]+$/g) ?? [];
  const ended = (index: number) =>
    complete || index < lines.length - 1 || /[\r\n]$/.test(lines[index]);
  let header = "";
  let fence = "";
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const marker = /^ {0,3}(`{3,}|~{3,})/.exec(line)?.[1];
    if (marker) {
      if (!fence) fence = marker;
      else if (marker.startsWith(fence)) fence = "";
      header = "";
    }
    if (!line.trim() || /^ {0,3}#{1,6}\s/.test(line)) header = "";
    if (
      !fence &&
      !header &&
      line.includes("|") &&
      i + 1 < lines.length &&
      isDelimiter(lines[i + 1])
    ) {
      const firstData = lines[i + 2];
      if (
        !ended(i + 1) ||
        (!complete &&
          (!firstData?.trim() ||
            (!ended(i + 2) && firstData.length <= MODEL_PAGE_TEXT)))
      )
        return;
      header = line + lines[++i];
      yield { text: header, tableRows: 1 };
    } else if (header) {
      if (!ended(i) && line.length + header.length <= MODEL_PAGE_TEXT) return;
      yield { text: line, tableHeader: header, tableRows: 1 };
    } else if (ended(i) || fence || !line.trimStart().startsWith("|")) {
      yield { text: line };
    }
  }
}

function safeLength(text: string, start: number, max: number) {
  const end = Math.min(text.length, start + max);
  const last = text.charCodeAt(end - 1);
  return end < text.length && last >= 0xd800 && last <= 0xdbff
    ? end - start - 1
    : end - start;
}

export function previewPages(rows: Iterable<SourceRow>): PreviewRow[][] {
  const pages: PreviewRow[][] = [];
  let page: PreviewRow[] = [];
  let units = 0;
  let count = 0;
  for (const source of rows) {
    if (source.label.length >= MODEL_PAGE_TEXT - 1) return [];
    let cell: PreviewRow | undefined;
    const newPage = () => {
      if (page.length) pages.push(page);
      page = [];
      units = count = 0;
      cell = undefined;
    };
    const incompleteSurrogate =
      !source.complete && /[\uD800-\uDBFF]$/.test(source.text);
    const text = incompleteSurrogate ? source.text.slice(0, -1) : source.text;
    const runs: Iterable<TextRun> =
      source.kind === "markdown"
        ? markdownRuns(text, source.complete)
        : [{ text }];
    for (const run of runs) {
      let position = 0;
      const wholeRow =
        run.tableRows &&
        run.text.length +
          (run.tableHeader?.length ?? 0) +
          source.label.length <=
          MODEL_PAGE_TEXT;
      // Rows that cannot fit on any page are shown as literal text slices.
      // A cut through a large cell must never create a new Markdown row.
      const kind =
        run.plain || (run.tableRows && !wholeRow) ? "plain" : source.kind;
      if (cell && cell.kind !== kind) newPage();
      do {
        const rowCost = run.tableRows ?? (cell ? 0 : 1);
        const labelCost = cell ? 0 : source.label.length;
        if (
          count + rowCost > MODEL_PAGE_ROWS ||
          units + labelCost + (wholeRow ? run.text.length : 2) > MODEL_PAGE_TEXT
        )
          newPage();
        if (!cell) {
          cell = { ...source, text: "", kind };
          page.push(cell);
          units += cell.label.length;
          if (run.tableHeader && wholeRow) {
            cell.text = run.tableHeader;
            units += run.tableHeader.length;
            count++;
          }
          if (!run.tableRows) count++;
        }
        if (run.tableRows && position === 0) count++;
        const length = safeLength(run.text, position, MODEL_PAGE_TEXT - units);
        cell.text += run.text.slice(position, position + length);
        units += length;
        position += length;
        if (position < run.text.length) newPage();
      } while (position < run.text.length);
    }
  }
  if (page.length) pages.push(page);
  return pages;
}
