// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode } from "react";
import { beforeEach, expect, it, vi } from "vitest";
import { TrajectoryBody } from "@/app/observability/components/TrajectoryBody";
import { BodyCache } from "@/lib/trajectory";
import { trajectoryService } from "@/services/trajectoryService";
import type { ContentChunk, ContentReference } from "@/types/trajectory";
import { body } from "./trajectoryFixtures";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/services/trajectoryService", () => ({
  trajectoryService: { content: vi.fn() },
}));

const content = vi.mocked(trajectoryService.content);
const chunkSize = 64 * 1024;
const encoder = new TextEncoder();
const decoder = new TextDecoder();

function archive(source: string) {
  const bytes = encoder.encode(source);
  const reference = {
    ...body("", false),
    byte_count: bytes.length,
    char_count: Array.from(source).length,
  };
  const read = (offset: number): ContentChunk => {
    let end = Math.min(bytes.length, offset + chunkSize);
    while (end < bytes.length && (bytes[end] & 0xc0) === 0x80) end--;
    return {
      text: decoder.decode(bytes.subarray(offset, end)),
      offset,
      next_offset: end,
      complete: end === bytes.length,
      offset_unit: "utf8_bytes",
      byte_count: reference.byte_count,
      char_count: reference.char_count,
    };
  };
  return { reference, read };
}

function modelBody(slot: string, reference: ContentReference, nodeId = "node") {
  return (
    <App>
      <TrajectoryBody
        model
        conversationId="1"
        nodeId={nodeId}
        slot={slot}
        reference={reference}
        cache={new BodyCache()}
        onLoaded={vi.fn()}
      />
    </App>
  );
}

beforeEach(() => {
  content.mockReset();
});

it("requests the first model chunk once in StrictMode and aborts it on unmount", async () => {
  const doc = archive(JSON.stringify({ content: "Late response" }));
  let resolve!: (value: ContentChunk) => void;
  content.mockImplementation(
    () =>
      new Promise((done) => {
        resolve = done;
      })
  );
  const view = render(
    <StrictMode>{modelBody("output", doc.reference)}</StrictMode>
  );
  await waitFor(() => expect(content).toHaveBeenCalled());
  expect(content.mock.calls.map((call) => call[2])).toEqual([0]);
  const signal = content.mock.calls[0][3]!;
  expect(signal.aborted).toBe(false);
  view.unmount();
  expect(signal.aborted).toBe(true);
  await act(async () => resolve(doc.read(0)));
  expect(content).toHaveBeenCalledTimes(1);
});

it.each(["input", "output", "reasoning"])(
  "renders complete Markdown rows from the first 64 KiB of a large wrapped %s and appends a split Unicode escape",
  async (slot) => {
    const markdown = [
      "| Path | City |",
      "| --- | --- |",
      "| C:\\notes.txt | 西安 |",
      "| Second | 东城 |",
      "",
      "Long message: " + "z".repeat(1024 * 1024),
    ].join("\n");
    const model =
      slot === "input"
        ? { messages: [{ role: "user", content: markdown }] }
        : slot === "output"
          ? { choices: [{ message: { content: markdown } }] }
          : { reasoning_content: markdown };
    const wrapped = JSON.stringify(
      JSON.stringify(model).replace("东", "\\u4e1c")
    );
    const cut = wrapped.indexOf("4e1c") + 2;
    const padding = chunkSize - encoder.encode(wrapped.slice(0, cut)).length;
    const source = " ".repeat(padding) + wrapped;
    const { reference, read } = archive(source);
    content.mockImplementation(async (_conversation, _id, offset) =>
      read(offset)
    );
    render(modelBody(slot, reference));

    const path = await screen.findByRole("cell", { name: "C:\\notes.txt" });
    const table = path.closest("table")!;
    expect(within(table).getAllByRole("row")).toHaveLength(2);
    expect(within(table).getByRole("cell", { name: "西安" })).toBeVisible();
    expect(within(table).queryByText("Second")).toBeNull();
    expect(screen.getByText("trajectory.partialContent")).toBeVisible();
    expect(content.mock.calls.map((call) => call[2])).toEqual([0]);

    await userEvent.click(
      screen.getByRole("button", { name: "trajectory.loadRemainingContent" })
    );
    const city = await screen.findByRole("cell", { name: "东城" });
    const updated = within(city.closest("table")!);
    expect(updated.getAllByRole("row")).toHaveLength(3);
    expect(
      updated.getAllByRole("cell", { name: "C:\\notes.txt" })
    ).toHaveLength(1);
    expect(content.mock.calls.map((call) => call[2])).toEqual([0, chunkSize]);
  }
);

it("previews an open model code block and completes it from the next chunk", async () => {
  const firstLine = "# Literal heading";
  const secondLine = 'print("**literal emphasis**")';
  const response = JSON.stringify({
    choices: [
      {
        delta: {
          content: [
            "<code>",
            firstLine,
            secondLine,
            "</code>",
            "",
            "## After code",
          ].join("\n"),
        },
      },
    ],
  });
  const cut = response.indexOf(firstLine) + firstLine.length;
  const source = " ".repeat(chunkSize - cut) + response;
  const { reference, read } = archive(source);
  content.mockImplementation(async (_conversation, _id, offset) =>
    read(offset)
  );
  render(modelBody("output", reference));

  const partial = await screen.findByRole("table", {
    name: "trajectory.output",
  });
  expect(partial.querySelector("pre code")?.textContent).toBe(firstLine + "\n");
  expect(within(partial).queryByRole("heading")).toBeNull();
  expect(screen.getByText("trajectory.partialContent")).toBeVisible();
  expect(content.mock.calls.map((call) => call[2])).toEqual([0]);

  await userEvent.click(
    screen.getByRole("button", { name: "trajectory.loadRemainingContent" })
  );
  const choices = await screen.findByRole("table", { name: "choices" });
  expect(choices.querySelector("pre code")?.textContent).toBe(
    [firstLine, secondLine, ""].join("\n")
  );
  expect(choices.querySelector("strong")).toBeNull();
  expect(
    within(choices).getByRole("heading", { name: "After code" })
  ).toBeVisible();
  expect(content.mock.calls.map((call) => call[2])).toEqual([0, chunkSize]);
});

it("limits the automatic search for the first row to two 64 KiB chunks", async () => {
  const source =
    " ".repeat(2 * chunkSize) +
    JSON.stringify({
      messages: [{ role: "user", content: "After the initial budget" }],
    });
  const { reference, read } = archive(source);
  content.mockImplementation(async (_conversation, _id, offset) =>
    read(offset)
  );
  render(modelBody("input", reference));
  await waitFor(() => expect(content).toHaveBeenCalledTimes(2));
  const more = await screen.findByRole("button", {
    name: "trajectory.loadRemainingContent",
  });
  expect(screen.queryByRole("table")).toBeNull();
  expect(content.mock.calls.map((call) => call[2])).toEqual([0, chunkSize]);
  await userEvent.click(more);
  expect(await screen.findByText("After the initial budget")).toBeVisible();
  expect(content.mock.calls.map((call) => call[2])).toEqual([
    0,
    chunkSize,
    2 * chunkSize,
  ]);
});

it("releases the model projection when a large prefix rolls into the text window", async () => {
  const source =
    " ".repeat(16 * chunkSize) +
    '{"messages":[{"role":"user","content":"tail"}]}';
  const { reference, read } = archive(source);
  content.mockImplementation(async (_conversation, _id, offset) =>
    read(offset)
  );
  const view = render(modelBody("input", reference));
  await screen.findByRole("button", {
    name: "trajectory.loadRemainingContent",
  });
  await waitFor(() => expect(content).toHaveBeenCalledTimes(2));
  for (let index = 2; index <= 16; index++)
    await act(async () => {
      fireEvent.click(
        screen.getByRole("button", { name: "trajectory.loadRemainingContent" })
      );
    });
  expect(content).toHaveBeenCalledTimes(17);
  expect(screen.getByText("trajectory.windowedContent")).toBeVisible();
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.queryByText("JSON")).toBeNull();
  expect(view.container.querySelector("pre code")?.textContent).toBe(
    source.slice(14 * chunkSize)
  );
  await userEvent.click(
    screen.getByRole("button", { name: "trajectory.previousChunk" })
  );
  expect(content.mock.calls.at(-1)?.[2]).toBe(13 * chunkSize);
  expect(screen.queryByText("trajectory.tableAwaitingContent")).toBeNull();
});

it.each(["trajectory.text", "JSON"])(
  "keeps successful rows on error and the user's %s mode when a retried read completes",
  async (mode) => {
    const user = userEvent.setup();
    const source = JSON.stringify({
      content: "First paragraph\n\n" + "z".repeat(chunkSize) + " tail",
    });
    const { reference, read } = archive(source);
    let resolve!: (value: ContentChunk) => void;
    content
      .mockResolvedValueOnce(read(0))
      .mockRejectedValueOnce({ code: "storage_unavailable" })
      .mockImplementationOnce(
        () =>
          new Promise((done) => {
            resolve = done;
          })
      );
    render(modelBody("output", reference));
    const table = await screen.findByRole("table", {
      name: "trajectory.output",
    });
    expect(table).toHaveTextContent("First paragraph");
    await user.click(screen.getByRole("button", { name: "trajectory.copy" }));
    expect(await navigator.clipboard.readText()).toBe(read(0).text);
    await userEvent.click(
      screen.getByRole("button", { name: "trajectory.loadRemainingContent" })
    );
    expect(
      await within(table.closest("section")!).findByRole("alert")
    ).toHaveTextContent("trajectory.errors.storage_unavailable");
    expect(
      screen.getByRole("table", { name: "trajectory.output" })
    ).toHaveTextContent("First paragraph");
    await userEvent.click(
      screen.getByRole("button", { name: "trajectory.retry" })
    );
    await userEvent.click(
      within(screen.getByRole("radiogroup")).getByText(mode)
    );
    await act(async () => resolve(read(chunkSize)));
    expect(content.mock.calls.map((call) => call[2])).toEqual([
      0,
      chunkSize,
      chunkSize,
    ]);
    expect(screen.queryByRole("table")).toBeNull();
    expect(document.querySelector("pre code")?.textContent).toBe(
      mode === "JSON" ? JSON.stringify(JSON.parse(source), null, 2) : source
    );
  }
);

it("discards the in-flight continuation and resets the preview when the node changes", async () => {
  const doc = archive(
    JSON.stringify({
      content: "Old node\n\n" + "x".repeat(chunkSize) + " late",
    })
  );
  let resolve!: (value: ContentChunk) => void;
  content.mockResolvedValueOnce(doc.read(0)).mockImplementationOnce(
    () =>
      new Promise((done) => {
        resolve = done;
      })
  );
  const view = render(modelBody("output", doc.reference, "old"));
  const table = await screen.findByRole("table", { name: "trajectory.output" });
  expect(table).toHaveTextContent("Old node");
  fireEvent.wheel(table, { deltaY: 1 });
  await waitFor(() => expect(content).toHaveBeenCalledTimes(2));
  const signal = content.mock.calls[1][3]!;
  view.rerender(modelBody("output", body('{"content":"New node"}'), "new"));
  expect(signal.aborted).toBe(true);
  await act(async () => resolve(doc.read(chunkSize)));
  expect(
    screen.getByRole("table", { name: "trajectory.output" })
  ).toHaveTextContent("New node");
  expect(screen.queryByText("Old node")).toBeNull();
  expect(screen.queryByText("trajectory.partialContent")).toBeNull();
});

it("navigates between already loaded request pages without fetching the body again", async () => {
  const source = JSON.stringify({
    messages: [{ role: "user", content: "Read the parameters" }],
    ...Object.fromEntries(
      Array.from({ length: 203 }, (_, index) => [`parameter_${index}`, index])
    ),
    description: "x".repeat(1024 * 1024),
  });
  render(modelBody("input", body(source)));
  expect(await screen.findByText("parameter_0")).toBeVisible();
  expect(screen.queryByText("parameter_202")).toBeNull();
  await userEvent.click(
    screen.getByRole("button", { name: "trajectory.nextTablePage" })
  );
  expect(await screen.findByText("parameter_202")).toBeVisible();
  expect(screen.queryByText("parameter_0")).toBeNull();
  await userEvent.click(
    screen.getByRole("button", { name: "trajectory.previousTablePage" })
  );
  expect(await screen.findByText("parameter_0")).toBeVisible();
  expect(content).not.toHaveBeenCalled();
});

it("continues a Markdown table on its next page and preserves that page when the body finishes", async () => {
  const items = Array.from({ length: 205 }, (_, i) => `Inventory item ${i}`);
  const markdown = [
    "| Item |",
    "| --- |",
    ...items.map((item) => `| ${item} |`),
    "",
  ].join("\n");
  const source = JSON.stringify({ content: markdown }) + " ".repeat(chunkSize);
  const { reference, read } = archive(source);
  content.mockImplementation(async (_conversation, _id, offset) =>
    read(offset)
  );
  render(modelBody("output", reference));
  const first = (await screen.findByText(items[0])).closest("table")!;
  const pageItems = (table: HTMLElement) =>
    [...table.querySelectorAll("tbody tr > td:first-child")].map(
      (cell) => cell.textContent
    );
  const firstPage = pageItems(first);
  expect(first.rows.length).toBeLessThanOrEqual(200);
  expect(screen.queryByText(items.at(-1)!)).toBeNull();

  await userEvent.click(
    screen.getByRole("button", { name: "trajectory.nextTablePage" })
  );
  const last = (await screen.findByText(items.at(-1)!)).closest("table")!;
  expect(
    within(last).getByRole("columnheader", { name: "Item" })
  ).toBeVisible();
  expect([...firstPage, ...pageItems(last)]).toEqual(items);
  expect(content.mock.calls.map((call) => call[2])).toEqual([0]);
  await userEvent.click(
    screen.getByRole("button", { name: "trajectory.loadRemainingContent" })
  );
  await waitFor(() =>
    expect(screen.queryByText("trajectory.partialContent")).toBeNull()
  );
  expect(screen.getByText(items.at(-1)!)).toBeVisible();
  expect(screen.queryByText(items[0])).toBeNull();
  expect(content.mock.calls.map((call) => call[2])).toEqual([0, chunkSize]);
});

it("moves a short fenced code block intact to the next preview page", async () => {
  const code = "const first = 1;\nconst second = 2;";
  const markdown = ["x".repeat(128 * 1024 - 40), "", "```ts", code, "```"].join(
    "\n"
  );
  render(modelBody("output", body(JSON.stringify({ content: markdown }))));
  const table = () => screen.getByRole("table", { name: "trajectory.output" });
  expect(table().querySelector("pre code")).toBeNull();
  await userEvent.click(
    screen.getByRole("button", { name: "trajectory.nextTablePage" })
  );
  const block = table().querySelector("pre code");
  expect(block).toBeVisible();
  expect(block).toHaveClass("language-ts");
  expect(block?.textContent).toBe(code + "\n");
});

it.each([
  { opening: "````text", closing: "````", marker: "`" },
  { opening: "~~~~text", closing: "~~~~", marker: "~" },
  { opening: "<code>", closing: "</code>", marker: "~" },
])(
  "keeps a long $opening block literal across pages and resumes Markdown after it",
  async ({ opening, closing, marker }) => {
    const user = userEvent.setup();
    const literal = [
      ...(opening === "<code>" ? ['print("</code>")', "# </code>"] : []),
      "# Literal heading",
      "**literal emphasis**",
      ...(marker === "~" ? ["", "| Example |", "| --- |", "| data |"] : []),
      marker.repeat(3),
      marker.repeat(4) + " not a closer",
      "still code",
    ].join("\n");
    const block = [opening, "x".repeat(128 * 1024), literal, closing, ""].join(
      "\n"
    );
    const source = JSON.stringify({ content: block + "\n# After code" });
    render(modelBody("output", body(source)));
    const firstPageText = screen
      .getByRole("table", { name: "trajectory.output" })
      .querySelector("pre code")?.textContent;
    await user.click(
      screen.getByRole("button", { name: "trajectory.nextTablePage" })
    );
    const table = screen.getByRole("table", { name: "trajectory.output" });
    const secondPageText = table.querySelector("pre code")?.textContent;
    expect([firstPageText, secondPageText].join("")).toBe(block);
    expect(table.textContent).toContain(literal);
    expect(table.querySelector("strong, td table")).toBeNull();
    expect(
      within(table).queryByRole("heading", { name: "Literal heading" })
    ).toBeNull();
    if (!screen.queryByRole("heading", { name: "After code" })) {
      await user.click(
        screen.getByRole("button", { name: "trajectory.nextTablePage" })
      );
    }
    expect(screen.getByRole("heading", { name: "After code" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "trajectory.copy" }));
    expect(await navigator.clipboard.readText()).toBe(source);
    expect(content).not.toHaveBeenCalled();
  }
);

it.each([
  { container: "quote", opening: "> ~~~", prefix: "> ", closing: [] },
  { container: "list", opening: "- ~~~", prefix: "  ", closing: ["  ~~~"] },
  {
    container: "tab-indented list",
    opening: "10.\t~~~",
    prefix: "\t",
    closing: [],
  },
])(
  "preserves a paged fence in a $container",
  async ({ opening, prefix, closing }) => {
    const markdown = [
      opening,
      prefix + "x".repeat(128 * 1024),
      prefix + "# Literal",
      ...closing,
      "# Outside",
    ].join("\n");
    render(modelBody("output", body(JSON.stringify({ content: markdown }))));
    const next = () =>
      screen.getByRole("button", { name: "trajectory.nextTablePage" });
    await userEvent.click(next());
    expect(screen.queryByRole("heading", { name: "Literal" })).toBeNull();
    expect(
      screen.getByRole("table", { name: "trajectory.output" })
    ).toHaveTextContent("# Literal");
    if (!screen.queryByRole("heading", { name: "Outside" }))
      await userEvent.click(next());
    const outside = screen.getByRole("heading", { name: "Outside" });
    expect(outside).toBeVisible();
    expect(outside.closest("blockquote, li")).toBeNull();
  }
);

it("clears an invalidated prefix and restarts an authorized retry at byte zero", async () => {
  const doc = archive(
    JSON.stringify({ content: "Protected text\n\n" + "x".repeat(chunkSize) })
  );
  content
    .mockResolvedValueOnce(doc.read(0))
    .mockRejectedValueOnce({ code: "invalid_reference" })
    .mockResolvedValueOnce(doc.read(0));
  render(modelBody("output", doc.reference));
  const table = await screen.findByRole("table", { name: "trajectory.output" });
  expect(table).toHaveTextContent("Protected text");
  fireEvent.wheel(table, { deltaY: 1 });
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "trajectory.errors.invalid_reference"
  );
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.queryByText("Protected text")).toBeNull();
  expect(screen.queryByRole("button", { name: "trajectory.copy" })).toBeNull();
  await userEvent.click(
    screen.getByRole("button", { name: "trajectory.retry" })
  );
  expect(
    await screen.findByRole("table", { name: "trajectory.output" })
  ).toHaveTextContent("Protected text");
  expect(content.mock.calls.map((call) => call[2])).toEqual([0, chunkSize, 0]);
});
