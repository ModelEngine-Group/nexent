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

const markdownParser = unified().use(remarkParse).use(remarkGfm);
const mathDelimiter = /\\[()[\]]|\[\/(?:inline|math)\]|\$/;
const preprocessProse = (text: string): string =>
  escapeCurrencyDollars(normalizeMathDelimiters(text));

export function preprocessChatMarkdown(text: string): string {
  const processed = preprocessProse(text);
  // Skip the extra parse for unchanged stream updates and plain prose.
  if (processed === text || !/[`\t]|~~~| {4}/.test(text)) return processed;

  // Preserve the original code slices, including fences still being streamed.
  let offset = 0;
  let output = "";
  visit(markdownParser.parse(text), (node) => {
    if (node.type !== "code" && node.type !== "inlineCode") return;
    const start = node.position?.start.offset;
    const end = node.position?.end.offset;
    if (start === undefined || end === undefined) return;
    const code = text.slice(start, end);
    // TeX quotes can resemble inline code. Only split at spans containing
    // math delimiters, including a lone opening or closing delimiter.
    if (node.type === "inlineCode" && !mathDelimiter.test(code)) return;
    output += preprocessProse(text.slice(offset, start)) + code;
    offset = end;
  });
  return offset ? output + preprocessProse(text.slice(offset)) : processed;
}
