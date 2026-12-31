// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect } from "playwright/test";
import { installTrajectoryFixture } from "../../infra/automation/d4/fixtures/trajectory";
import { journey } from "../../infra/automation/d4/runner/journey";

journey("CHAT-TRAJECTORY-ROUND-SCROLL-D4-001", async ({ page, contract }) => {
  const base = process.env.NEXENT_BASE_URL || "http://localhost:3000";
  const fixture = await installTrajectoryFixture(
    page,
    (req, status) => contract.expectMock5xx(req, status),
    base,
  );
  const total = 20;
  fixture.shortRoundCount = total;
  const writes: string[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (
      request.method() !== "GET" &&
      /\/api\/(?:trajectory\/|agent\/run$)/.test(path)
    )
      writes.push(path);
  });
  contract.deferCleanup(async () => {
    await page.unrouteAll({ behavior: "wait" });
    await page.context().clearCookies();
    expect(await page.context().cookies()).toEqual([]);
  });
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto(base + "/zh/observability");
  const open = page
    .locator(".trajectory-table-panel")
    .getByRole("button", { name: "Friday", exact: true });
  const timeline = page.locator(".trajectory-timeline");
  const roundRows = timeline.getByRole("tree").locator(":scope > [data-round]");
  const visibleRounds = () =>
    roundRows.evaluateAll((rows) =>
      rows.map((row) => Number(row.getAttribute("data-round"))),
    );
  const windowFrom = (first: number) =>
    Array.from({ length: 4 }, (_, index) => first + index);
  const expectWindow = async (first: number) => {
    await expect.poll(visibleRounds).toEqual(windowFrom(first));
  };
  const reads = () =>
    fixture.reads
      .filter((url) => url.pathname.endsWith("/snapshot"))
      .map((url) => Number(url.searchParams.get("trajectory_id")));

  await contract.precondition(
    contract.expectedIds("preconditions")[0],
    async () => {
      await expect(open).toBeVisible();
      await expect(
        page.getByRole("cell", { name: "20 轮", exact: true }),
      ).toBeVisible();
    },
  );
  const [initial, scroll, navigation] = contract.expectedIds("steps");
  const [initialResult, scrollResult, navigationResult] =
    contract.expectedIds("assertions");
  await contract.step(initial, async () => {
    await open.click();
    await expect(timeline).toBeVisible();
    await page.waitForLoadState("networkidle");
    await expectWindow(1);
  });
  await contract.assertion(initialResult, async () => {
    expect(reads()).toEqual(windowFrom(1));
    await expect(timeline.getByRole("treeitem")).toHaveCount(2);
    await expect(
      timeline.getByText("本轮未记录调用节点", { exact: true }),
    ).toHaveCount(2);
    expect(
      await timeline.evaluate((el) => el.scrollHeight <= el.clientHeight + 1),
    ).toBe(true);
    expect(writes).toEqual([]);
  });
  await contract.step(scroll, async () => {
    await timeline.hover();
    for (let last = 5; last <= total; last++) {
      await page.mouse.wheel(0, 180);
      await expectWindow(last - 3);
    }
    for (let first = total - 4; first >= 2; first--) {
      await page.mouse.wheel(0, -180);
      await expectWindow(first);
    }
  });
  await contract.assertion(scrollResult, async () => {
    await page.waitForLoadState("networkidle");
    expect(await visibleRounds()).toEqual(windowFrom(2));
    expect(reads()).toEqual([
      ...Array.from({ length: total }, (_, index) => index + 1),
      ...Array.from({ length: total - 5 }, (_, index) => total - 4 - index),
    ]);
    expect(writes).toEqual([]);
  });
  await contract.step(navigation, async () => {
    await expect(
      page.getByRole("button", { name: "加载较早轮次" }),
    ).toHaveCount(0);
    await timeline.press("PageUp");
    await expectWindow(1);
    await page.waitForLoadState("networkidle");
    expect(await visibleRounds()).toEqual(windowFrom(1));
    const firstPage = fixture.reads.filter(
      (url) =>
        !url.pathname.endsWith("/snapshot") && !url.searchParams.has("cursor"),
    );
    expect(firstPage).toHaveLength(2);
    expect(firstPage[1].searchParams.get("snapshot_id")).toBe(
      "conversation-snapshot",
    );
    await page.getByRole("button", { name: "加载更多", exact: true }).click();
    await expectWindow(2);
  });
  await contract.assertion(navigationResult, async () => {
    await page.waitForLoadState("networkidle");
    expect(await visibleRounds()).toEqual(windowFrom(2));
    expect(reads().slice(-2)).toEqual([1, 5]);
    expect(writes).toEqual([]);
  });
});
