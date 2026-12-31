// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkParse from "remark-parse";
import { unified } from "unified";

const MARKDOWN_PLUGINS = [remarkGfm];
const markdownParser = unified().use(remarkParse).use(remarkGfm);

function isTableBlock(block: string) {
  if (!block.includes("|") || !block.includes("\n")) return false;
  const [table, extra] = markdownParser
    .parse(block)
    .children.filter((node) => node.type !== "heading");
  if (table?.type !== "table" || extra) return false;
  const width = table.children[0].children.length;
  const lines = block.split("\n");
  return table.children.every(
    (row) =>
      row.children.length === width &&
      (width > 1 || /^\s*\|.*\|\s*$/.test(lines[row.position!.start.line - 1]))
  );
}

export function recoverTableNewlines(text: string) {
  if (
    !text.includes("|") ||
    !text.includes("\\n") ||
    /[\r\n]|``|~~~/.test(text)
  )
    return text;
  const escaped = /`[^`]*`|(?<!\\)\\(?:r\\n|n)/g;
  const breaks: string[] = [];
  let start = 0;
  let insideRow = false;
  const framed = text.replace(escaped, (token, offset: number) => {
    if (token.startsWith("`")) return token;
    const part = text.slice(start, offset).trim();
    start = offset + token.length;
    // A lone opening pipe can start a cell whose entire content is the escape.
    const closes = /(?<!\\)\|$/.test(part);
    insideRow = insideRow
      ? !closes
      : part.startsWith("|") && (part === "|" || !closes);
    if (insideRow) return token;
    breaks.push(token);
    return "\n";
  });

  const blocks = framed.split(/(\n{2,})/);
  let nextBreak = 0;
  const original = blocks.map((block) =>
    block.replace(/\n/g, () => breaks[nextBreak++])
  );
  const preview = blocks.map((block, i) => {
    if (isTableBlock(block)) return block;
    const loose = original[i].replace(escaped, (token) =>
      token.startsWith("`") ? token : "\n"
    );
    return loose !== block && isTableBlock(loose) ? loose : original[i];
  });
  return preview
    .map((block, i) => {
      const nextToTable =
        preview[i - 1] !== original[i - 1] ||
        preview[i + 1] !== original[i + 1];
      return i % 2 === 1 && nextToTable ? blocks[i] : block;
    })
    .join("");
}

export function TrajectoryMarkdown({ text }: { text: string }) {
  return (
    <ReactMarkdown
      remarkPlugins={MARKDOWN_PLUGINS}
      skipHtml
      disallowedElements={["img"]}
    >
      {recoverTableNewlines(text)}
    </ReactMarkdown>
  );
}
