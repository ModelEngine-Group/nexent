// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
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
const chunk = (
  text: string,
  offset: number,
  complete = false
): ContentChunk => ({
  text,
  offset,
  next_offset: offset + new TextEncoder().encode(text).length,
  complete,
  offset_unit: "utf8_bytes",
  byte_count: 12,
  char_count: 4,
});
function mount(
  reference = body("preview", false),
  cache = new BodyCache(),
  onInvalidated = vi.fn()
) {
  const view = render(
    <App>
      <TrajectoryBody
        reference={reference}
        slot="input"
        conversationId="1"
        nodeId="node"
        cache={cache}
        onLoaded={vi.fn()}
        onInvalidated={onInvalidated}
      />
    </App>
  );
  return {
    ...view,
    pre: () => view.container.querySelector("pre")!,
    text: () => view.container.querySelector("pre code")?.textContent,
  };
}
beforeEach(() => content.mockReset());

describe("automatic trajectory body loading", () => {
  it("loads the first chunk and waits for bottom scrolling before appending", async () => {
    content
      .mockResolvedValueOnce(chunk("中文", 0))
      .mockResolvedValueOnce(chunk("后续", 6, true));
    const cache = new BodyCache();
    const view = mount(undefined, cache);
    await waitFor(() =>
      expect(view.text()).toBe(JSON.stringify({ content: "中文" }, null, 2))
    );
    expect(content).toHaveBeenCalledTimes(1);
    expect(
      screen.queryByRole("button", { name: "trajectory.nextChunk" })
    ).not.toBeInTheDocument();
    Object.defineProperties(view.pre(), {
      clientHeight: { configurable: true, value: 100 },
      scrollHeight: { configurable: true, value: 300 },
    });
    fireEvent.scroll(view.pre(), { target: { scrollTop: 50 } });
    expect(content).toHaveBeenCalledTimes(1);
    fireEvent.scroll(view.pre(), { target: { scrollTop: 200 } });
    await waitFor(() =>
      expect(view.text()).toBe(JSON.stringify({ content: "中文后续" }, null, 2))
    );
    expect(content.mock.calls.map((call) => call[2])).toEqual([0, 6]);
    expect(cache.matches("node:", "文后")).toBe(true);
    fireEvent.scroll(view.pre(), { target: { scrollTop: 220 } });
    expect(content).toHaveBeenCalledTimes(2);
  });

  it("uses downward wheel input for content shorter than the viewport and deduplicates pending reads", async () => {
    let resolve!: (value: ContentChunk) => void;
    content.mockResolvedValueOnce(chunk("中文", 0)).mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        })
    );
    const view = mount();
    await waitFor(() => expect(view.text()).toContain("中文"));
    fireEvent.wheel(view.pre(), { deltaY: -10 });
    expect(content).toHaveBeenCalledTimes(1);
    fireEvent.wheel(view.pre(), { deltaY: 10 });
    fireEvent.wheel(view.pre(), { deltaY: 10 });
    expect(content).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("status")).toHaveTextContent(
      "trajectory.loadingContent"
    );
    await act(async () => resolve(chunk("后续", 6, true)));
    expect(view.text()).toContain("中文后续");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("retries the failed offset without duplicating preceding text", async () => {
    content
      .mockResolvedValueOnce(chunk("中文", 0))
      .mockRejectedValueOnce({ code: "storage_unavailable" })
      .mockResolvedValueOnce(chunk("后续", 6, true));
    const view = mount();
    await waitFor(() => expect(view.text()).toContain("中文"));
    fireEvent.wheel(view.pre(), { deltaY: 1 });
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "trajectory.errors.storage_unavailable"
    );
    fireEvent.wheel(view.pre(), { deltaY: 1 });
    expect(content).toHaveBeenCalledTimes(2);
    await userEvent.click(
      screen.getByRole("button", { name: "trajectory.retry" })
    );
    await waitFor(() => expect(view.text()).toContain("中文后续"));
    expect(content.mock.calls.map((call) => call[2])).toEqual([0, 6, 6]);
    expect(view.text()).not.toContain("中文中文");
  });

  it("retries a failed first chunk at zero", async () => {
    content
      .mockRejectedValueOnce({ code: "storage_unavailable" })
      .mockResolvedValueOnce(chunk("中文", 0, true));
    const view = mount();
    await screen.findByRole("alert");
    await userEvent.click(
      screen.getByRole("button", { name: "trajectory.retry" })
    );
    await waitFor(() => expect(view.text()).toContain("中文"));
    expect(content.mock.calls.map((call) => call[2])).toEqual([0, 0]);
  });

  it.each([
    body("complete", true),
    { ...body("missing", false), availability: "not_returned" },
    { ...body("no reference", false), content_id: null },
  ] satisfies ContentReference[])(
    "does not fetch complete or unavailable content: %s",
    (reference) => {
      mount(reference);
      expect(content).not.toHaveBeenCalled();
    }
  );

  it("invalidates the viewer and cache when an automatic request loses authorization", async () => {
    const cache = new BodyCache();
    cache.set("private", "private content");
    const error = { code: "invalid_reference" };
    const invalidated = vi.fn();
    content.mockRejectedValueOnce(error);
    mount(undefined, cache, invalidated);
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith(error));
    expect(cache.bytes).toBe(0);
    expect(content).toHaveBeenCalledTimes(1);
  });

  it("rejects a non-advancing offset instead of repeating requests", async () => {
    content.mockResolvedValueOnce({ ...chunk("", 0), next_offset: 0 });
    const view = mount();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "trajectory.errors.invalid_parameters"
    );
    expect(view.pre()).toBeNull();
    expect(content).toHaveBeenCalledTimes(1);
  });

  it("rejects a next offset that counts UTF-16 characters instead of UTF-8 bytes", async () => {
    content.mockResolvedValueOnce({ ...chunk("中文", 0), next_offset: 2 });
    const cache = new BodyCache();
    const view = mount(undefined, cache);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "trajectory.errors.invalid_parameters"
    );
    expect(view.pre()).toBeNull();
    expect(cache.bytes).toBe(0);
    expect(content).toHaveBeenCalledTimes(1);
  });

  it("evicts old search entries without interrupting a small preview", async () => {
    content
      .mockResolvedValueOnce(chunk("中文", 0))
      .mockResolvedValueOnce(chunk("后续", 6, true));
    const cache = new BodyCache(6);
    const view = mount(undefined, cache);
    await waitFor(() => expect(view.text()).toContain("中文"));
    fireEvent.wheel(view.pre(), { deltaY: 1 });
    await waitFor(() => expect(view.text()).toContain("中文后续"));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(cache.get("node:input:0")).toBeUndefined();
    expect(cache.get("node:input:6")).toBe("后续");
    expect(cache.bytes).toBe(6);
    expect(content).toHaveBeenCalledTimes(2);
  });

  it("searches contiguous UTF-8 chunks in byte order without joining gaps or stale snapshots", () => {
    const cache = new BodyCache();
    cache.setChunk("node:input:", chunk("A", 0), true);
    cache.setChunk("node:input:", chunk("C", 4, true), false);
    cache.setChunk("node:output:", chunk("B", 1, true), true);
    expect(cache.matches("node:", "ac")).toBe(false);
    expect(cache.matches("node:", "ab")).toBe(false);
    cache.setChunk("node:input:", chunk("中", 1), false);
    expect(cache.matches("node:", "a中c")).toBe(true);
    cache.setChunk("node:input:", chunk("Z", 0, true), true);
    expect(cache.matches("node:", "中c")).toBe(false);
    expect(cache.matches("node:", "b")).toBe(true);
    expect(cache.bytes).toBe(4);
  });

  it("reads past 16 MiB with bounded DOM and search cache, then reopens an evicted UTF-8 block", async () => {
    const size = 64 * 1024;
    const total = 256 * size + 5;
    const firstEnd = size - 2;
    const read = (offset: number) => {
      const end = offset === 0 ? firstEnd : Math.min(total, offset + size);
      const prefix = offset === firstEnd ? "😀" : "";
      const text = prefix + "a".repeat(end - offset - (prefix ? 4 : 0));
      return {
        ...chunk(text, offset, end === total),
        byte_count: total,
        char_count: total - 3,
      };
    };
    content.mockImplementation(async (_conversation, _id, offset) =>
      read(offset)
    );
    const cache = new BodyCache();
    const view = mount({ ...body("", false), byte_count: total }, cache);
    const next = await screen.findByRole("button", {
      name: "trajectory.nextChunk",
    });
    const previous = screen.getByRole("button", {
      name: "trajectory.previousChunk",
    });
    expect(previous).toBeDisabled();
    expect(view.pre()).toHaveClass("is-wrapped");
    expect(screen.queryByText("JSON")).toBeNull();
    for (let index = 1; index <= 256; index++) {
      await act(async () => {
        fireEvent.click(next);
      });
      expect(content.mock.calls.at(-1)?.[2]).toBe(
        firstEnd + (index - 1) * size
      );
      expect(
        view.pre().querySelectorAll("[data-offset]").length
      ).toBeLessThanOrEqual(3);
      expect(cache.bytes).toBeLessThanOrEqual(cache.limit);
    }
    expect(cache.get("node:input:0")).toBeUndefined();
    expect(next).toBeDisabled();
    expect(previous).toBeEnabled();
    expect(view.text()?.length).toBe(2 * size + 7);
    expect(screen.queryByRole("alert")).toBeNull();
    const user = userEvent.setup();
    await user.click(
      screen.getByRole("button", { name: "trajectory.copyWindow" })
    );
    expect(await navigator.clipboard.readText()).toBe(view.text());

    for (let index = 253; index >= 0; index--) {
      await act(async () => {
        fireEvent.click(previous);
      });
      expect(content.mock.calls.at(-1)?.[2]).toBe(
        index ? firstEnd + (index - 1) * size : 0
      );
    }
    expect(view.text()).toContain("😀");
    expect(previous).toBeDisabled();
    expect(next).toBeEnabled();
    expect(content).toHaveBeenCalledTimes(511);
  });

  it("retries a failed reverse read at the recorded byte boundary and rejects gaps", async () => {
    const total = 2 * 1024 * 1024;
    const ranges = ["开", "😀", "中", "文"].map((text, index) => ({
      ...chunk(text, [0, 3, 7, 10][index]),
      byte_count: total,
    }));
    for (const range of ranges) content.mockResolvedValueOnce(range);
    const view = mount(undefined, new BodyCache(4));
    await screen.findByText("trajectory.windowedContent");
    for (let index = 0; index < 3; index++)
      await act(async () => {
        fireEvent.wheel(view.pre(), { deltaY: 1 });
      });
    expect(view.text()).toBe("😀中文");
    content
      .mockResolvedValueOnce(chunk("wrong", 0))
      .mockResolvedValueOnce(ranges[0]);
    fireEvent.wheel(view.pre(), { deltaY: -1 });
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "trajectory.errors.invalid_parameters"
    );
    expect(view.text()).toBe("😀中文");
    await userEvent.click(
      screen.getByRole("button", { name: "trajectory.retry" })
    );
    await waitFor(() => expect(view.text()).toBe("开😀中"));
    expect(content.mock.calls.map((call) => call[2])).toEqual([
      0, 3, 7, 10, 0, 0,
    ]);
  });

  it("holds a retained line in place while scrolling across both window edges", async () => {
    content.mockImplementation(async (_conversation, _id, offset) => ({
      ...chunk("ABCD"[offset], offset),
      byte_count: 2 * 1024 * 1024,
    }));
    const view = mount();
    await screen.findByText("trajectory.windowedContent");
    for (let index = 0; index < 2; index++)
      await act(async () => {
        fireEvent.wheel(view.pre(), { deltaY: 1 });
      });
    const pre = view.pre();
    Object.defineProperties(pre, {
      clientHeight: { configurable: true, value: 100 },
      scrollHeight: { configurable: true, value: 300 },
    });
    const anchor = pre.querySelector<HTMLElement>('[data-offset="1"]')!;
    vi.spyOn(anchor, "getBoundingClientRect").mockImplementation(
      () =>
        new DOMRect(
          0,
          (anchor.previousElementSibling ? 100 : 0) - pre.scrollTop,
          100,
          100
        )
    );
    fireEvent.scroll(pre, { target: { scrollTop: 200 } });
    await waitFor(() => expect(view.text()).toBe("BCD"));
    expect(pre.scrollTop).toBe(100);
    fireEvent.scroll(pre, { target: { scrollTop: 0 } });
    await waitFor(() => expect(view.text()).toBe("ABC"));
    expect(pre.scrollTop).toBe(100);
    expect(content.mock.calls.map((call) => call[2])).toEqual([0, 1, 2, 3, 0]);
  });

  it("discards a late result after unmounting", async () => {
    let resolve!: (value: ContentChunk) => void;
    content.mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        })
    );
    const cache = new BodyCache();
    const view = mount(undefined, cache);
    await waitFor(() => expect(content).toHaveBeenCalledOnce());
    const signal = content.mock.calls[0][3]!;
    view.unmount();
    expect(signal.aborted).toBe(true);
    await act(async () => resolve(chunk("late", 0, true)));
    expect(cache.bytes).toBe(0);
  });

  it("aborts the previous node and resets the content when selection changes", async () => {
    let resolve!: (value: ContentChunk) => void;
    content
      .mockImplementationOnce(
        () =>
          new Promise((done) => {
            resolve = done;
          })
      )
      .mockResolvedValueOnce(chunk("新节点", 0, true));
    const cache = new BodyCache();
    const props = {
      reference: body("preview", false),
      slot: "input",
      conversationId: "1",
      cache,
      onLoaded: vi.fn(),
    };
    const view = render(
      <App>
        <TrajectoryBody {...props} nodeId="old" />
      </App>
    );
    await waitFor(() => expect(content).toHaveBeenCalledOnce());
    const signal = content.mock.calls[0][3]!;
    view.rerender(
      <App>
        <TrajectoryBody {...props} nodeId="new" />
      </App>
    );
    expect(signal.aborted).toBe(true);
    await waitFor(() =>
      expect(view.container.querySelector("pre code")?.textContent).toContain(
        "新节点"
      )
    );
    await act(async () => resolve(chunk("旧节点", 0, true)));
    expect(view.container.querySelector("pre code")?.textContent).not.toContain(
      "旧节点"
    );
    expect(cache.get("old:input:0")).toBeUndefined();
    expect(content.mock.calls.map((call) => call[2])).toEqual([0, 0]);
  });
});

// Unrelated UI updates must not parse large bodies again.
describe("trajectory body rendering cost", () => {
  it("reuses JSON formatting when only expansion changes", () => {
    const text = JSON.stringify({ content: "example" });
    const parse = vi.spyOn(JSON, "parse");
    const view = mount(body(text));
    const before = parse.mock.calls.filter(([value]) => value === text).length;
    expect(before).toBeGreaterThan(0);
    fireEvent.click(
      screen.getByRole("button", { name: "trajectory.expandContent" })
    );
    expect(parse.mock.calls.filter(([value]) => value === text)).toHaveLength(
      before
    );
    expect(view.text()).toContain("example");
    parse.mockRestore();
  });
});
