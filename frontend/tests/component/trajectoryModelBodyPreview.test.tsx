// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, it } from "vitest";
import { ModelBodyPreview } from "@/app/observability/components/modelBodyPreview";

const pageLength = 128 * 1024;

it("keeps empty choice message and delta objects as named JSON fields", () => {
  const preview = new ModelBodyPreview("output");
  const fields = [
    { label: "message", kind: "json", text: "{}" },
    { label: "delta", kind: "json", text: "{}" },
  ];
  preview.append('{"choices":[{"message":{},"delta":{', false);
  expect(preview.page(0).rows).toMatchObject(fields.slice(0, 1));
  preview.append("}}]}" + " ".repeat(1024 * 1024), true);
  expect(preview.page(0).rows).toMatchObject(fields);
});

it.each(["input", "output", "reasoning"] as const)(
  "continues a long %s value on the next page without dropping or splitting a surrogate pair",
  (slot) => {
    const label =
      slot === "input" ? "user" : slot === "output" ? "content" : "reasoning";
    const value =
      "a".repeat(pageLength - label.length - 1) + "😀中文".repeat(4);
    const source = JSON.stringify(
      slot === "input"
        ? { messages: [{ role: "user", content: value }] }
        : value
    );
    const preview = new ModelBodyPreview(slot);
    preview.append(source.slice(0, 64 * 1024), false);
    const firstRead = preview.page(0);
    expect(firstRead.rows).toHaveLength(1);
    expect(firstRead.rows[0].text).toMatch(/^a+$/);
    preview.append(source.slice(64 * 1024), true);
    expect(preview.page(0).pageCount).toBe(2);
    const textPages = [0, 1].map((page) =>
      preview
        .page(page)
        .rows.map((row) => row.text)
        .join("")
    );
    for (const part of textPages) {
      expect(part.length).toBeLessThanOrEqual(pageLength);
      expect(part).not.toMatch(/^[\uDC00-\uDFFF]|[\uD800-\uDBFF]$/);
    }
    expect(textPages.join("")).toBe(value);
  }
);

it("keeps the original order and one copy of each message across a 200-row boundary", () => {
  const messages = Array.from({ length: 205 }, (_, i) => ({
    role: "user",
    content: `message-${i}`,
  }));
  const source = JSON.stringify({ messages });
  const preview = new ModelBodyPreview("input");
  const split = source.indexOf("message-203");
  preview.append(source.slice(0, split), false);
  const initialPage = preview.page(0).rows;
  expect(initialPage).toHaveLength(200);
  preview.append(source.slice(split), true);
  expect(preview.page(0).rows.map((row) => row.text)).toEqual(
    initialPage.map((row) => row.text)
  );
  expect(preview.page(1).pageCount).toBe(2);
  const all = [...preview.page(0).rows, ...preview.page(1).rows];
  expect(all.map((row) => row.text)).toEqual(
    messages.map((message) => message.content)
  );
});

it("preserves complete rows of a historical escaped Markdown table while its next row is open", () => {
  const markdown = [
    "| Path |",
    "| --- |",
    "| C:\\notes.txt |",
    "| Second record |",
  ].join("\\n");
  const source = JSON.stringify({ content: markdown });
  const beforeFirstRow = source.indexOf("notes.txt") + 2;
  const split = source.indexOf("Second") + 3;
  const preview = new ModelBodyPreview("output");
  preview.append(source.slice(0, beforeFirstRow), false);
  expect(preview.page(0).rows).toEqual([]);
  preview.append(source.slice(beforeFirstRow, split), false);
  expect(preview.page(0).rows[0].text.trimEnd().split("\n")).toEqual([
    "| Path |",
    "| --- |",
    "| C:\\notes.txt |",
  ]);
  preview.append(source.slice(split), true);
  expect(preview.page(0).rows[0].text).toContain("| Second record |");
});

it("publishes only a complete role and decoded text parts as a message arrives", () => {
  const preview = new ModelBodyPreview("input");
  preview.append('{"messages":[{"role":"us', false);
  expect(preview.page(0).rows).toEqual([]);
  preview.append('er","content":[{"type":"input_text","text":"Hel', false);
  expect(preview.page(0).rows).toMatchObject([{ label: "user", text: "Hel" }]);
  preview.append(
    'lo"},{"type":"image_url","image_url":{"url":"/image"}}]}]}',
    true
  );
  expect(preview.page(0).rows).toMatchObject([
    { label: "user", text: "Hello", nonTextParts: 1 },
  ]);
});
