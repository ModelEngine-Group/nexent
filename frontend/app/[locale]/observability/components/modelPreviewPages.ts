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
  fenced?: boolean;
  plain?: boolean;
}

function isDelimiter(line: string) {
  return line
    .trim()
    .replace(/^\||\|$/g, "")
    .split("|")
    .every((cell) => /^:?-+:?$/.test(cell.trim()));
}

// A list item continues at its content indent. A block quote repeats its marker.
// Leaving either container also terminates a fence without an explicit closer.
type Container = number | ">";
const quotePrefix = /^ {0,3}> ?/;
const listPrefix = /^ {0,3}(?:[-+*]|\d{1,9}[.)])( {1,4}(?! )| |(?=[\r\n]|$))/;

function containerLine(line: string, containers: Container[]) {
  // CommonMark measures container indentation in four-column tab stops.
  if (line.includes("\t")) {
    line = line.replace(/^[\t >+*\d.)-]+/, (prefix) =>
      prefix
        .split("\t")
        .reduce(
          (left, right) => left + " ".repeat(4 - (left.length % 4)) + right
        )
    );
  }
  let depth = 0;
  for (const container of containers) {
    if (container === ">") {
      const quote = quotePrefix.exec(line);
      if (!quote) break;
      line = line.slice(quote[0].length);
    } else {
      if (!line.startsWith(" ".repeat(container)) && /[^ \t\r\n]/.test(line))
        break;
      line = line.slice(container);
    }
    depth++;
  }
  return { line, depth };
}

const modelCodeOpen = /^ {0,3}<code>/;
const modelCodeClose = "</code>";
const markdownLines = /[^\n\r]*(?:\r\n|\n|\r)|[^\n\r]+$/g;

// Keep paging and rendering on the same Python boundary, including partial input.
function modelCodeEnd(lines: string[], start: number) {
  let quote = "";
  let offset = 0;
  for (let end = start; end < lines.length; end++) {
    const line = lines[end];
    for (let i = 0; i < line.length; i++) {
      const char = line[i];
      if (quote) {
        if (char === "\\") {
          i += line.startsWith("\r\n", i + 1) ? 2 : 1;
        } else if (line.startsWith(quote, i)) {
          i += quote.length - 1;
          quote = "";
        } else if (quote.length === 1 && (char === "\n" || char === "\r")) {
          quote = "";
        }
      } else if (char === "#") {
        break;
      } else if (char === '"' || char === "'") {
        quote = line.startsWith(char.repeat(3), i) ? char.repeat(3) : char;
        i += quote.length - 1;
      } else if (line.startsWith(modelCodeClose, i)) {
        return { end, close: offset + i };
      }
    }
    offset += line.length;
  }
  return { end: lines.length - 1, close: -1 };
}

function* fencedBlocks(lines: string[]) {
  const containers: Container[] = [];
  for (let i = 0; i < lines.length; i++) {
    const current = containerLine(lines[i], containers);
    let line = current.line;
    containers.length = current.depth;
    if (!containers.length && modelCodeOpen.test(line)) {
      const { end, close } = modelCodeEnd(lines, i);
      yield { start: i, end, close };
      i = end;
      continue;
    }
    let prefix;
    while ((prefix = quotePrefix.exec(line) ?? listPrefix.exec(line))) {
      const [marker, listPadding] = prefix;
      if (listPadding === undefined) containers.push(">");
      else containers.push(listPadding ? marker.length : marker.length + 1);
      line = line.slice(marker.length);
    }
    const opening = /^ {0,3}(`{3,}|~{3,})([^\r\n]*)/.exec(line);
    if (!opening || (opening[1][0] === "`" && opening[2].includes("`")))
      continue;
    const start = i;
    while (i + 1 < lines.length) {
      const next = containerLine(lines[i + 1], containers);
      if (next.depth !== containers.length) break;
      i++;
      const closing = /^ {0,3}(`{3,}|~{3,})[ \t]*(?:\r\n|\r|\n)?$/.exec(
        next.line
      );
      if (closing?.[1].startsWith(opening[1])) break;
    }
    yield { start, end: i, close: undefined };
  }
}

// Render model action blocks as Markdown code without interpreting embedded HTML.
// Tags inside ordinary Markdown fences remain literal examples of the protocol.
export function formatModelCodeBlocks(text: string): string {
  if (!text.includes("<code>")) return text;
  const lines: string[] = text.match(markdownLines) ?? [];
  for (const { start, end, close } of fencedBlocks(lines)) {
    if (close === undefined) continue;
    const block = lines.slice(start, end + 1).join("");
    const code = (close < 0 ? block : block.slice(0, close))
      .replace(modelCodeOpen, "")
      .replace(/^(?:\r\n|[\r\n])/, "");
    // Use a fence longer than any possible closing fence in the code itself.
    let fence = "~~~";
    for (const [, run] of code.matchAll(/^ {0,3}(~{3,})[ \t]*$/gm)) {
      if (run.length >= fence.length) fence = run + "~";
    }
    const after = close < 0 ? "" : block.slice(close + modelCodeClose.length);
    const beforeFence = code && !/[\r\n]$/.test(code) ? "\n" : "";
    const afterFence = after && !/^[ \t]*(?:[\r\n]|$)/.test(after) ? "\n" : "";
    lines.fill("", start, end);
    lines[end] = `${fence}\n${code}${beforeFence}${fence}${afterFence}${after}`;
  }
  return lines.join("");
}

// All table rows except the last line of an open field have a known end.
// A repeated header on a display-page boundary keeps its continuation a GFM table.
function* markdownRuns(text: string, complete: boolean): Generator<TextRun> {
  const hasPipes = text.includes("|");
  const hasFence = /```|~~~|<code>/.test(text);
  if (!hasPipes && !hasFence) {
    yield { text };
    return;
  }
  if (hasPipes && !/[\n\r]/.test(text) && text.includes("\\n")) {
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
  const lines = text.match(markdownLines) ?? [];
  const ended = (index: number) =>
    complete || index < lines.length - 1 || /[\r\n]$/.test(lines[index]);
  const fences = hasFence ? fencedBlocks(lines) : undefined;
  let fence = fences?.next().value;
  let header = "";
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (fence && fence.start === i) {
      yield { text: lines.slice(i, fence.end + 1).join(""), fenced: true };
      i = fence.end;
      fence = fences?.next().value;
      header = "";
      continue;
    }
    if (!line.trim() || /^ {0,3}#{1,6}\s/.test(line)) header = "";
    if (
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
    } else if (ended(i) || !line.trimStart().startsWith("|")) {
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
      const keepTogether = run.fenced || run.tableRows;
      const fitsPage =
        keepTogether &&
        run.text.length +
          (run.tableHeader?.length ?? 0) +
          source.label.length <=
          MODEL_PAGE_TEXT;
      // Each page renders Markdown independently. Keep complete blocks together
      // and render oversized fences or table rows literally across pages.
      const kind =
        run.plain || (keepTogether && !fitsPage) ? "plain" : source.kind;
      if (cell && cell.kind !== kind) newPage();
      do {
        const rowCost = run.tableRows ?? (cell ? 0 : 1);
        const labelCost = cell ? 0 : source.label.length;
        if (
          count + rowCost > MODEL_PAGE_ROWS ||
          units + labelCost + (fitsPage ? run.text.length : 2) > MODEL_PAGE_TEXT
        )
          newPage();
        if (!cell) {
          cell = { ...source, text: "", kind };
          page.push(cell);
          units += cell.label.length;
          if (run.tableHeader && fitsPage) {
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
