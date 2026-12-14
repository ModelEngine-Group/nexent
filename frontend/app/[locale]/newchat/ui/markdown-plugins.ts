// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  escapeCurrencyDollars,
  normalizeMathDelimiters,
} from "@assistant-ui/react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import remarkParse from "remark-parse";
import rehypeKatex from "rehype-katex";
import type { Root } from "mdast";
import { unified, type PluggableList, type Plugin } from "unified";
import { visit } from "unist-util-visit";

// remark-math treats single-line $$...$$ as inline math. Model answers also
// use that common display form, including several formulas on the same line.
const remarkDisplayMath: Plugin<[], Root> = () => (tree, file) => {
  const source = String(file);
  visit(tree, "inlineMath", (node) => {
    const offset = node.position?.start.offset;
    if (offset !== undefined && source.startsWith("$$", offset) && node.data) {
      node.data.hProperties = {
        ...node.data.hProperties,
        className: ["language-math", "math-display"],
      };
    }
  });
};

// Share syntax support across answer, streaming reasoning and saved reasoning.
export const chatRemarkPlugins: PluggableList = [
  remarkGfm,
  remarkMath,
  remarkDisplayMath,
];
export const chatRehypePlugins: PluggableList = [
  [rehypeKatex, { throwOnError: false, strict: false, trust: false }],
];

const markdown = unified().use(remarkParse);
const normalizeProse = (text: string) =>
  escapeCurrencyDollars(normalizeMathDelimiters(text));

export function preprocessChatMarkdown(text: string): string {
  if (
    !/[$\\]|\[\/(?:math|inline)\]/.test(text) ||
    !/`|~~~|^ {4}|^\t/m.test(text)
  )
    return normalizeProse(text);

  // Use Markdown's own code boundaries so literal examples keep their delimiters.
  let result = "";
  let cursor = 0;
  visit(markdown.parse(text), (node) => {
    if (node.type !== "code" && node.type !== "inlineCode") return;
    const start = node.position?.start.offset;
    const end = node.position?.end.offset;
    if (start === undefined || end === undefined) return;
    result +=
      normalizeProse(text.slice(cursor, start)) + text.slice(start, end);
    cursor = end;
  });
  return result + normalizeProse(text.slice(cursor));
}
