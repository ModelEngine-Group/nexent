// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkParse from "remark-parse";
import { unified } from "unified";

const MARKDOWN_PLUGINS = [remarkGfm];
const markdownParser = unified().use(remarkParse).use(remarkGfm);

function recoverTableNewlines(text: string) {
  if (
    !text.includes("|") ||
    !text.includes("\\n") ||
    /[\r\n]|``|~~~/.test(text)
  )
    return text;

  // Preserve inline code and escaped backslashes when testing the table shape.
  const candidate = text.replace(/`[^`]*`|(?<!\\)\\(?:r\\n|n)/g, (token) =>
    token.startsWith("`") ? token : "\n"
  );
  return candidate !== text &&
    markdownParser
      .parse(candidate)
      .children.some((node) => node.type === "table")
    ? candidate
    : text;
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
