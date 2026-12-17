// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { TrajectoryNodeDetail } from "@/app/observability/components/TrajectoryNodeDetail";
import { BodyCache } from "@/lib/trajectory";
import { trajectoryService } from "@/services/trajectoryService";
import type { TrajectoryNode } from "@/types/trajectory";
import { body, traceNode } from "./trajectoryFixtures";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: { defaultValue?: string }) =>
      options?.defaultValue ?? key,
  }),
}));
vi.mock("@/services/trajectoryService", () => ({
  trajectoryService: { content: vi.fn() },
}));

const content = vi.mocked(trajectoryService.content);
const markdown =
  "### Inventory\n\n| Item | Count |\n| --- | --- |\n| Pen | 2 |";

function renderNode(overrides: Partial<TrajectoryNode>) {
  render(
    <App>
      <TrajectoryNodeDetail
        node={traceNode({ kind: "model", ...overrides })}
        conversationId="1"
        cache={new BodyCache()}
        onParent={vi.fn()}
        onLoaded={vi.fn()}
      />
    </App>
  );
}

function section(slot: "input" | "output" | "reasoning") {
  return screen
    .getByRole("button", { name: `trajectory.${slot}` })
    .closest("section")!;
}

beforeEach(() => content.mockReset());

it("shows response fields and nested provider choices and copies the original response", async () => {
  const user = userEvent.setup();
  const response = {
    model: "model-a",
    choices: [
      {
        index: 0,
        message: { role: "assistant", content: markdown },
        finish_reason: "stop",
      },
      { index: 1, delta: { content: "**Second answer**" } },
    ],
    usage: { total_tokens: 12 },
  };
  const text = JSON.stringify(response);
  renderNode({ output: body(text) });
  const output = section("output");
  const table = within(output).getByRole("table", {
    name: "trajectory.output",
  });
  const choices = within(table).getByRole("table", { name: "choices" });

  expect(table.closest(".ant-table-wrapper")?.parentElement).toBe(output);
  expect(within(table).getByRole("rowheader", { name: "usage" })).toBeVisible();
  expect(table).toHaveTextContent('{"total_tokens":12}');
  expect(
    within(choices).getByRole("rowheader", { name: "1. finish_reason" })
  ).toBeVisible();
  expect(
    within(choices).getByRole("heading", { name: "Inventory" })
  ).toBeVisible();
  expect(within(choices).getByRole("table")).toHaveTextContent("Pen");
  expect(within(choices).getByText("Second answer").tagName).toBe("STRONG");

  await user.click(
    within(output).getByRole("button", { name: "trajectory.copy" })
  );
  expect(await navigator.clipboard.readText()).toBe(text);
  const modes = within(within(output).getByRole("radiogroup"));
  expect(modes.queryByText("Markdown")).toBeNull();
  await user.click(modes.getByText("JSON"));
  expect(output.querySelector("pre code")?.textContent).toBe(
    JSON.stringify(response, null, 2)
  );
  await user.click(modes.getByText("trajectory.text"));
  expect(output.querySelector("pre code")?.textContent).toBe(text);
  await user.click(modes.getByText("trajectory.table"));
  expect(
    within(output).getByRole("table", { name: "trajectory.output" })
  ).toBeVisible();
});

it("shows multiline model code in delta content and copies the original response", async () => {
  const user = userEvent.setup();
  const code = [
    'result = upload_to_s3(file_path="homepage.html")',
    "if result:",
    '    print("<img src=preview.png>", result)',
  ].join("\n");
  const source = JSON.stringify({
    choices: [
      { delta: { content: `\n\n<code>\n${code}\n</code>`, role: "assistant" } },
    ],
  });
  renderNode({ output: body(source) });
  const output = section("output");
  const choices = within(output).getByRole("table", { name: "choices" });
  const row = within(choices)
    .getByRole("rowheader", { name: "content" })
    .closest("tr")!;
  const block = row.querySelector("pre code");
  expect(block).toBeVisible();
  expect(block?.textContent).toContain(code);
  expect(row.querySelector("img")).toBeNull();
  await user.click(
    within(output).getByRole("button", { name: "trajectory.copy" })
  );
  expect(await navigator.clipboard.readText()).toBe(source);
});

it.each([
  'print("</code>")',
  "print('</code>')  # </code>",
  'print("escaped \\" </code>")',
  '# </code> with an unmatched "',
  'text = """first\n</code>\nlast"""',
  "text = r'''first\n</code>\nlast'''",
  'text = "first\\\n</code>"',
])("keeps Python data and comments inside the action for %s", (line) => {
  const code = [line, "print(42)"].join("\n");
  const text = `<code>\n${code}\n</code>\n\n# After action`;
  renderNode({ output: body(JSON.stringify({ content: text })) });
  const output = section("output");
  expect(output.querySelector("pre code")?.textContent).toBe(code + "\n");
  expect(
    within(output).getByRole("heading", { name: "After action" })
  ).toBeVisible();
});

it("preserves Markdown around model code and literal tags inside fenced examples", () => {
  const example = "<code>\nexample()\n</code>";
  const action = [
    'document = """',
    "```",
    "",
    "~~~~",
    "# Literal heading",
    '"""',
  ].join("\n");
  const text = [
    "## Actions",
    "",
    "```xml",
    example,
    "```",
    "",
    "<code>",
    action,
    "</code>",
    "",
    "**Next action**",
    "",
    "<code>print(document)</code>",
  ].join("\n");
  renderNode({ output: body(JSON.stringify({ content: text })) });
  const output = section("output");
  expect(
    within(output).getByRole("heading", { name: "Actions" })
  ).toBeVisible();
  expect(within(output).getByText("Next action").tagName).toBe("STRONG");
  expect(
    within(output).queryByRole("heading", { name: "Literal heading" })
  ).toBeNull();
  expect(
    Array.from(
      output.querySelectorAll("pre code"),
      (block) => block.textContent
    )
  ).toEqual([example + "\n", action + "\n", "print(document)\n"]);
});

it("automatically reads a second chunk when the first contains no response fields", async () => {
  const text = JSON.stringify({ choices: [{ delta: { content: markdown } }] });
  const first = text.slice(0, 4);
  content
    .mockResolvedValueOnce({
      text: first,
      offset: 0,
      next_offset: first.length,
      complete: false,
      offset_unit: "utf8_bytes",
      byte_count: text.length,
      char_count: text.length,
    })
    .mockResolvedValueOnce({
      text: text.slice(first.length),
      offset: first.length,
      next_offset: text.length,
      complete: true,
      offset_unit: "utf8_bytes",
      byte_count: text.length,
      char_count: text.length,
    });
  renderNode({ output: body(first, false) });
  const output = section("output");
  const table = await within(output).findByRole("table", {
    name: "trajectory.output",
  });
  expect(table).toHaveTextContent("Pen");
  expect(content.mock.calls.map((call) => call[2])).toEqual([0, first.length]);
});

it.each(["\\n", "\\r\\n"])(
  "recovers escaped table rows while preserving cell contents and the original response",
  async (separator) => {
    const user = userEvent.setup();
    const text = [
      "### Inventory",
      "",
      "| Item | Count |",
      "| --- | --- |",
      "| C:\\notes.txt | literal\\r\\n |",
      "| `literal\\n` | 2 |",
    ].join(separator);
    const source = JSON.stringify(
      JSON.stringify({ choices: [{ message: { content: text } }] })
    );
    renderNode({ output: body(source) });
    const output = section("output");
    const choices = within(output).getByRole("table", { name: "choices" });
    expect(
      within(choices).getByRole("heading", { name: "Inventory" })
    ).toBeVisible();
    const table = within(choices).getByRole("table");
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(
      within(rows[1])
        .getAllByRole("cell")
        .map((cell) => cell.textContent)
    ).toEqual(["C:\\notes.txt", "literal\\r\\n"]);
    expect(within(rows[2]).getByText("literal\\n").tagName).toBe("CODE");
    expect(within(rows[2]).getByRole("cell", { name: "2" })).toBeVisible();
    await user.click(
      within(output).getByRole("button", { name: "trajectory.copy" })
    );
    expect(await navigator.clipboard.readText()).toBe(source);
    await user.click(
      within(within(output).getByRole("radiogroup")).getByText(
        "trajectory.text"
      )
    );
    expect(output.querySelector("pre code")?.textContent).toBe(source);
  }
);

it.each([
  ["Item | Count", "--- | ---", "Pen | 2"],
  ["| Item | Count", "| --- | ---", "| Pen | 2"],
  ["Item | Count |", " --- | --- |", "Pen | 2 |"],
  ["| Item | Count |", "--- | ---", "| Pen | 2 |"],
])("recovers complete rows with optional GFM outer pipes", (...lines) => {
  renderNode({ output: body(lines.join("\\n")) });
  const table = within(section("output")).getByRole("table", {
    name: "trajectory.output",
  });
  const row = within(table).getByRole("row", { name: "Pen 2" });
  expect(
    within(row)
      .getAllByRole("cell")
      .map((cell) => cell.textContent)
  ).toEqual(["Pen", "2"]);
});

it("preserves literal escapes in the header and body of a one-column table", () => {
  const source = [
    "| C:\\new |",
    "| :--- |",
    "| \\n |",
    "| C:\\notes.txt |",
    "| before\\n\\nafter |",
    "",
    "See C:\\notes.txt",
  ].join("\\n");
  renderNode({ output: body(source) });
  const output = section("output");
  const table = within(output)
    .getByRole("columnheader", { name: "C:\\new" })
    .closest("table")!;
  expect(
    within(table)
      .getAllByRole("cell")
      .map((cell) => cell.textContent)
  ).toEqual(["\\n", "C:\\notes.txt", "before\\n\\nafter"]);
  expect(within(output).getByText("See C:\\notes.txt")).toBeVisible();
});

it.each([
  [
    "A literal\\nsequence | outside a table",
    "A literal\\nsequence | outside a table",
  ],
  [
    "| Label |\\n| Invalid separator |\\n| Value |",
    "| Label |\\n| Invalid separator |\\n| Value |",
  ],
  ["| Label |\\\\n| --- |\\\\n| Value |", "| Label |\\n| --- |\\n| Value |"],
  [
    "Name | File\\n--- | ---\\nA | C:\\notes.txt\\nB | value",
    "Name | File\\n--- | ---\\nA | C:\\notes.txt\\nB | value",
  ],
] as const)(
  "keeps literal escapes without a recoverable table",
  (value, visible) => {
    renderNode({ output: body(value) });
    const output = section("output");
    expect(within(output).getAllByRole("table")).toHaveLength(1);
    expect(within(output).getByText(visible)).toBeVisible();
  }
);

it("renders stored text parts for model thinking and preserves the raw text view", async () => {
  const user = userEvent.setup();
  const reasoning = JSON.stringify([
    { type: "text", text: "**Compare" },
    { type: "image_url", image_url: { url: "/private-image" } },
    { type: "text", text: " policies**" },
  ]);
  renderNode({ reasoning: body(reasoning) });
  const thinking = section("reasoning");
  const table = within(thinking).getByRole("table", {
    name: "trajectory.reasoning",
  });
  expect(
    within(table).getByRole("rowheader", { name: "reasoning" })
  ).toBeVisible();
  expect(within(table).getByText("Compare policies").tagName).toBe("STRONG");
  expect(table).not.toHaveTextContent("/private-image");
  await user.click(
    within(within(thinking).getByRole("radiogroup")).getByText(
      "trajectory.text"
    )
  );
  expect(thinking.querySelector("pre code")?.textContent).toBe(reasoning);
});

it.each([
  [
    "output",
    JSON.stringify({ content_parts: [{ type: "text", text: "**Visible**" }] }),
  ],
  ["output", JSON.stringify("**Visible**")],
  ["reasoning", "**Visible**"],
] as const)("renders historical %s bodies inside the table", (slot, value) => {
  renderNode({ [slot]: body(value) });
  const table = within(section(slot)).getByRole("table", {
    name: `trajectory.${slot}`,
  });
  expect(within(table).getByText("Visible").tagName).toBe("STRONG");
});

it("leaves tool calls and response metadata as literal JSON cells", () => {
  renderNode({
    output: body(
      JSON.stringify({
        choices: [
          {
            message: {
              content: null,
              tool_calls: [{ id: "call", name: "**Tool**" }],
            },
          },
        ],
        metadata: "**literal**",
      })
    ),
  });
  const output = section("output");
  const choices = within(output).getByRole("table", { name: "choices" });
  expect(
    within(choices).getByRole("rowheader", { name: "tool_calls" })
  ).toBeVisible();
  expect(choices).toHaveTextContent('[{"id":"call","name":"**Tool**"}]');
  expect(output).toHaveTextContent('"**literal**"');
  expect(output.querySelector("strong")).toBeNull();
});

it("displays the unavailable state for missing model thinking", () => {
  renderNode({});
  const thinking = section("reasoning");
  expect(thinking).toHaveTextContent("trajectory.bodyUnavailable");
  expect(
    within(thinking).queryByRole("radio", { name: "trajectory.table" })
  ).toBeNull();
});

it.each([
  ["{}", "tableUnsupportedFormat"],
  ["null", "tableUnsupportedFormat"],
])("falls back to JSON when the model response is empty", (raw, reason) => {
  renderNode({ output: body(raw) });
  const output = section("output");
  expect(
    within(output).queryByRole("radio", { name: "trajectory.table" })
  ).toBeNull();
  expect(output.querySelector("pre code")?.textContent).toBe(raw);
  expect(within(output).getByText("trajectory." + reason)).toBeVisible();
});

it("does not interpret HTML or fetch Markdown images from a model result", () => {
  const text =
    "**Visible**\n\n<div id='raw-html'>HTML</div>\n\n![Image](/markdown.png)";
  renderNode({ output: body(text) });
  const output = section("output");
  expect(within(output).getByText("Visible").tagName).toBe("STRONG");
  expect(output.querySelector("#raw-html, img")).toBeNull();
});

it.each(["agent", "tool", "phase", "unknown"])(
  "offers only text and JSON for %s bodies",
  async (kind) => {
    const user = userEvent.setup();
    const raw = JSON.stringify({ content: markdown, ok: false });
    renderNode({
      kind,
      input: body(raw),
      output: body(raw),
      reasoning: body(raw),
    });
    for (const slot of ["input", "reasoning", "output"] as const) {
      const display = section(slot);
      const modes = within(within(display).getByRole("radiogroup"));
      expect(modes.getAllByRole("radio")).toHaveLength(2);
      expect(within(display).queryByRole("table")).toBeNull();
      expect(
        within(display).queryByRole("heading", { name: "Inventory" })
      ).toBeNull();
      expect(display.querySelector("pre code")?.textContent).toBe(
        JSON.stringify(JSON.parse(raw), null, 2)
      );
      await user.click(modes.getByText("trajectory.text"));
      expect(display.querySelector("pre code")?.textContent).toBe(raw);
    }
  }
);
