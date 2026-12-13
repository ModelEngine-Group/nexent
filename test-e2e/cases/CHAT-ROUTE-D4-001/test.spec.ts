// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";
import { prepareWorkbench } from "../../infra/automation/d4/fixtures/workbench-controls";

journey("CHAT-ROUTE-D4-001", async ({ page, contract }) => {
  const now = Date.now();
  const mounts = (version: number) => ({
    schema_version: 4,
    mode: "single_agent_chat",
    agent_mounts: [{ agent_id: 7, version_no: version }],
    skill_mounts: [],
  });
  const histories = [
    {
      conversation_id: 100,
      conversation_title: "Route saved A",
      create_time: now,
      update_time: now,
      workbench_config: mounts(3),
    },
    {
      conversation_id: 101,
      conversation_title: "Route saved C",
      create_time: now - 1000,
      update_time: now - 1000,
      workbench_config: mounts(4),
    },
  ];
  let state!: Awaited<ReturnType<typeof prepareWorkbench>>;
  let origin = 0;
  const results = [false, false, false, false, false];
  const detailReads: string[] = [];
  const candidateReads: string[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (/^\/api\/agent\/(published_list(?:\/page)?|discovery)$/.test(path))
      candidateReads.push(path);
    if (request.method() === "GET" && /^\/api\/conversation\/\d+$/.test(path))
      detailReads.push(path);
  });
  const expectOneRead = async (before: number, id: string) => {
    await expect(draft).toBeEnabled();
    await page.waitForLoadState("networkidle");
    expect(detailReads.slice(before)).toEqual([`/api/conversation/${id}`]);
  };
  const draft = page.getByRole("textbox", { name: "对话输入", exact: true });
  const names = ["Saved Agent v3", "Saved Agent v4"];
  const expectAgentName = async (index: number) => {
    await expect(page.getByRole("dialog")).toHaveCount(0);
    const chips = page.locator('[data-slot="composer-resources"]');
    await expect(chips.locator("span[title]")).toHaveText([names[index]]);
    expect(candidateReads).toEqual([]);
  };
  const a = page
    .locator("button[data-radix-collection-item]")
    .filter({ hasText: "Route saved A" });
  const c = page
    .locator("button[data-radix-collection-item]")
    .filter({ hasText: "Route saved C" });
  const selected = (row: typeof a) =>
    expect(row.locator("..")).toHaveAttribute("data-active", "true");
  const expectUrl = async (id: string | null) => {
    await expect
      .poll(() => new URL(page.url()).searchParams.get("conversation_id"))
      .toBe(id);
    const url = new URL(page.url());
    expect(url.searchParams.has("thread_id")).toBe(false);
    expect(url.searchParams.get("qa_route")).toBe("keep");
    expect(url.hash).toBe("#messages");
  };

  await contract.precondition(
    contract.expectedIds("preconditions")[0],
    async () => {
      await page.setViewportSize({ width: 1200, height: 900 });
      state = await prepareWorkbench(page, 1, { histories });
      await page.route("**/api/agent/workbench/capabilities/preview", (route) => {
        const { agent_id, version_no } = route.request().postDataJSON();
        expect(agent_id).toBe(7);
        expect([3, 4]).toContain(version_no);
        return route.fulfill({
          json: {
            data: {
              agent_id,
              version_no,
              display_name: names[version_no === 3 ? 0 : 1],
              default_skill_mounts: [],
              knowledge: {},
            },
          },
        });
      });
      const url = new URL(page.url());
      url.search = "?thread_id=100&qa_route=keep";
      url.hash = "messages";
      const before = detailReads.length;
      await page.goto(url.toString());
      await selected(a);
      await expect(draft).toBeVisible();
      await expectOneRead(before, "100");
      origin = await page.evaluate(() => performance.timeOrigin);
    },
  );
  await contract.step(contract.expectedIds("steps")[0], async () => {
    await expectAgentName(0);
    await draft.fill("Keep the A composer while switching");
    let before = detailReads.length;
    await c.click();
    await selected(c);
    await expectUrl("101");
    await expectOneRead(before, "101");
    await expectAgentName(1);
    await draft.fill("Keep the C composer while switching");
    before = detailReads.length;
    await a.click();
    await selected(a);
    await expectUrl("100");
    await expectOneRead(before, "100");
    await expectAgentName(0);
    before = detailReads.length;
    await a.click();
    await page.waitForLoadState("networkidle");
    expect(detailReads.slice(before)).toEqual([]);
    await expect(draft).toHaveValue("Keep the A composer while switching");
    expect(await page.evaluate(() => performance.timeOrigin)).toBe(origin);
    results[0] = true;
  });
  await contract.step(contract.expectedIds("steps")[1], async () => {
    await c.click();
    await expectUrl("101");
    await expect(draft).toHaveValue("Keep the C composer while switching");
    const before = detailReads.length;
    await page.reload();
    await selected(c);
    await expectUrl("101");
    await expect(draft).toBeVisible();
    await expectOneRead(before, "101");
    await expectAgentName(1);
    results[4] = true;
    results[3] = true;
    expect(await page.evaluate(() => performance.timeOrigin)).not.toBe(origin);
    results[1] = true;
  });
  await contract.step(contract.expectedIds("steps")[2], async () => {
    await page.getByRole("button", { name: "新对话", exact: true }).click();
    await expectUrl(null);
    await page.reload();
    await expectUrl(null);
    await expect(draft).toBeVisible();
    await expect(page.locator('[data-active="true"]')).toHaveCount(0);
    results[2] = true;
  });
  for (const [index, id] of contract.expectedIds("assertions").entries()) {
    await contract.assertion(id, async () => {
      expect(results[index]).toBe(true);
      expect(state.writes).toEqual([]);
    });
  }
});
