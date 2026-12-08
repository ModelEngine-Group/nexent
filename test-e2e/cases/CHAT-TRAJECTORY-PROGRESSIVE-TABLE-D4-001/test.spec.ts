// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";
import {
  bodyChunkBytes,
  installTrajectoryFixture,
} from "../../infra/automation/d4/fixtures/trajectory";

journey(
  "CHAT-TRAJECTORY-PROGRESSIVE-TABLE-D4-001",
  async ({ page, contract }) => {
    const base = process.env.NEXENT_BASE_URL || "http://localhost:3000";
    const padding = "x".repeat(1024 * 1024);
    const input = JSON.stringify({
      messages: [{ role: "user", content: "首屏输入\n" + padding }],
    });
    const fencedOutput = [
      "~~~text",
      ("a".repeat(1024) + "\n").repeat(140),
      "# Literal heading",
      "~~~",
      "# Published heading",
      "",
    ].join("\n");
    const output = (indent: number) =>
      " ".repeat(indent) +
      JSON.stringify({
        choices: [
          {
            message: {
              content:
                "| Item | State |\n| --- | --- |\n| Visible | ready |\n| Continued | complete |\n\n" +
                fencedOutput +
                "\n" +
                padding,
            },
          },
        ],
      });
    // JSON whitespace sets the wire boundary without moving the table down the screen.
    const lineStart = Buffer.byteLength(output(0).split("| Continued")[0]);
    const response = output(bodyChunkBytes - lineStart - 5);
    const sources = { input, output: response };
    type Slot = keyof typeof sources;
    const reads: Record<Slot, number[]> = { input: [], output: [] };
    const reference = (slot: Slot) => ({
      content_id: "preview-" + slot,
      availability: "available" as const,
      complete: false as const,
      text: null,
      byte_count: Buffer.byteLength(sources[slot]),
      char_count: sources[slot].length,
    });
    const state = await installTrajectoryFixture(
      page,
      (req, status) => contract.expectMock5xx(req, status),
      base,
      {
        input: reference("input"),
        output: reference("output"),
      },
    );
    contract.deferCleanup(async () => {
      await page.unrouteAll({ behavior: "wait" });
      await page.context().clearCookies();
    });
    await page.route("**/contents/preview-*", async (route) => {
      const url = new URL(route.request().url());
      const slot = url.pathname.endsWith("preview-input") ? "input" : "output";
      const source = Buffer.from(sources[slot]);
      const offset = Number(url.searchParams.get("offset"));
      expect(route.request().method()).toBe("GET");
      expect(Number(url.searchParams.get("limit"))).toBe(bodyChunkBytes);
      reads[slot].push(offset);
      const next = Math.min(source.length, offset + bodyChunkBytes);
      await route.fulfill({
        json: {
          code: 0,
          data: {
            text: source.subarray(offset, next).toString("utf8"),
            offset,
            next_offset: next,
            byte_count: source.length,
            char_count: sources[slot].length,
            complete: next === source.length,
            offset_unit: "utf8_bytes",
          },
        },
      });
    });
    await page.goto(base + "/zh/observability");
    const records = page.locator(".trajectory-table-panel");
    const body = (label: string) =>
      page.locator(".trajectory-body").filter({
        has: page.getByRole("button", { name: label, exact: true }),
      });
    const result = body("输出");
    const visible = result.getByRole("row", {
      name: "Visible ready",
      exact: true,
    });
    const continued = result.getByRole("row", {
      name: "Continued complete",
      exact: true,
    });
    await contract.precondition(
      contract.expectedIds("preconditions")[0],
      async () => {
        await expect(
          records.getByRole("button", { name: "Friday", exact: true }),
        ).toBeVisible();
        expect(reference("input").byte_count).toBeGreaterThan(1024 * 1024);
        expect(reference("output").byte_count).toBeGreaterThan(1024 * 1024);
        expect(
          Buffer.from(response)
            .subarray(bodyChunkBytes - 5, bodyChunkBytes)
            .toString(),
        ).toBe("| Con");
      },
    );
    const [first, more, paginate] = contract.expectedIds("steps");
    const [firstResult, moreResult, pageResult] =
      contract.expectedIds("assertions");
    await contract.step(first, async () => {
      await records
        .getByRole("button", { name: "Friday", exact: true })
        .click();
      await page.getByRole("treeitem", { name: /DeepSeek/ }).click();
      await expect(
        body("输入").getByRole("rowheader", { name: "user", exact: true }),
      ).toBeVisible();
      await expect(body("输入").getByRole("table").first()).toContainText(
        "首屏输入",
      );
      await expect(visible).toBeVisible();
      expect(
        await visible.evaluate((row) => {
          const viewport = row.closest(".trajectory-table-scroll");
          if (!viewport) return false;
          const bounds = viewport.getBoundingClientRect();
          const data = row.getBoundingClientRect();
          return (
            viewport.scrollTop === 0 &&
            data.top >= bounds.top &&
            data.bottom <= bounds.bottom
          );
        }),
      ).toBe(true);
      await expect(continued).toHaveCount(0);
      await expect(
        result.getByRole("cell", { name: /^Con(tinued)?$/ }),
      ).toHaveCount(0);
      await expect(result.getByText(/部分内容/).first()).toBeVisible();
    });
    await contract.assertion(firstResult, async () => {
      expect(reads).toEqual({ input: [0], output: [0] });
      expect(state.writes).toEqual([]);
    });
    await contract.step(more, async () => {
      await result.getByRole("button", { name: /继续加载/ }).click();
      await expect(continued).toBeVisible();
    });
    await contract.assertion(moreResult, async () => {
      await expect(visible).toHaveCount(1);
      await expect(continued).toHaveCount(1);
      expect(reads).toEqual({ input: [0], output: [0, bodyChunkBytes] });
      expect(state.writes).toEqual([]);
    });
    await contract.step(paginate, async () => {
      const load = result.getByRole("button", { name: /继续加载/ });
      const next = result.getByRole("button", { name: "下一页" });
      const previous = result.getByRole("button", { name: "上一页" });
      for (const offset of [2 * bodyChunkBytes, 3 * bodyChunkBytes]) {
        if (!(await load.isVisible())) await next.click();
        await load.click();
        await expect.poll(() => reads.output.at(-1)).toBe(offset);
      }
      const literalHeading = result.getByRole("heading", {
        name: "Literal heading",
      });
      const published = result.getByRole("heading", {
        name: "Published heading",
      });
      const code = result
        .locator("pre code")
        .filter({ hasText: "# Literal heading" });
      // The continued code and following Markdown may occupy separate display pages.
      while (await previous.isEnabled()) await previous.click();
      await expect(visible).toBeVisible();
      await next.click();
      let sawCode = false;
      do {
        await expect(literalHeading).toHaveCount(0);
        if (await code.isVisible()) sawCode = true;
        if (await published.isVisible()) break;
        if (!(await next.isEnabled())) break;
        await next.click();
      } while (true);
      expect(sawCode).toBe(true);
      await expect(published).toBeVisible();
      while (await previous.isEnabled()) await previous.click();
      await expect(visible).toBeVisible();
    });
    await contract.assertion(pageResult, async () => {
      expect(reads).toEqual({
        input: [0],
        output: [0, bodyChunkBytes, 2 * bodyChunkBytes, 3 * bodyChunkBytes],
      });
      expect(state.writes).toEqual([]);
    });
  },
);
