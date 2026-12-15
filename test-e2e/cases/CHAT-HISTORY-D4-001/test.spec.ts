// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect } from "playwright/test";
import { mockAgentChatDiscovery, prepareWorkbench } from "../../infra/automation/d4/fixtures/workbench-controls";
import { journey } from "../../infra/automation/d4/runner/journey";

journey("CHAT-HISTORY-D4-001", async ({ page, contract }) => {
  const timestamp = Date.now();
  const histories = [42, 43].map((id) => ({
    conversation_id: id,
    conversation_title: `Paged history ${id}`,
    agent_id: 7,
    create_time: timestamp,
    update_time: timestamp,
  }));
  const reads: Array<[number, string | null]> = [];
  const directoryReads: Array<[number, string]> = [];
  let failNext = false;
  const base = process.env.NEXENT_BASE_URL ?? "http://localhost:3031";
  const viewport = page.locator("[data-conversation-history-viewport]");
  const answer = (turn: number) => viewport.getByText(`History answer ${turn}`, { exact: true });
  const directory = page.getByRole("navigation", { name: "问题目录", exact: true });
  const tick = (turn: number) => directory.getByRole("button", { name: `跳转到：History question ${turn}`, exact: true });
  const earlier = () => page.getByRole("button", { name: "加载更早的消息", exact: true });
  const latest = page.getByRole("button", { name: "返回最新消息", exact: true });
  let state: Awaited<ReturnType<typeof prepareWorkbench>>;

  await contract.precondition(contract.expectedIds("preconditions")[0], async () => {
    state = await prepareWorkbench(page, 1, { histories });
    await mockAgentChatDiscovery(page, [{
      id: "7", agent_id: 7, name: "History Agent", display_name: "History Agent",
      is_available: true, is_main_agent: true, current_version_no: 1, model_ids: [1],
    }]);
    await page.route(/\/api\/conversation\/(42|43)\/questions(?:[/?]|$)/, async (route) => {
      const url = new URL(route.request().url());
      const [, , , id, , messageId] = url.pathname.split("/");
      const cursor = url.searchParams.get("cursor");
      directoryReads.push([Number(id), messageId ?? cursor ?? "recent"]);
      await route.fulfill({ json: { code: 0, data: {
        items: Array.from({ length: 40 }, (_, offset) => {
          const turn = offset + 66;
          return { message_id: turn * 2 - 1, summary: `History question ${turn}`, create_time: timestamp + turn, has_attachment: false };
        }),
        next_cursor: "directory-older",
      } } });
    });
    await page.route(/\/api\/conversation\/(42|43)(?:\?|$)/, async (route) => {
      const url = new URL(route.request().url());
      const id = Number(url.pathname.split("/").at(-1));
      const cursor = url.searchParams.get("cursor");
      expect(url.searchParams.get("turn_limit")).toBe("20");
      reads.push([id, cursor]);
      if (cursor === "5" && failNext) {
        failNext = false;
        await route.fulfill({ status: 429, json: { message: "Controlled failure" } });
        return;
      }
      const end = cursor ? Number(cursor) : 105;
      const start = Math.max(1, end - 19);
      const length = end - start + 1;
      const next = start > 1 ? String(start - 1) : null;
      const message = Array.from({ length }, (_, offset) => start + offset).flatMap((turn) => [
        { message_id: turn * 2 - 1, role: "user", message_index: (turn - 1) * 2, message: `History question ${turn}` },
        { message_id: turn * 2, role: "assistant", message_index: turn * 2 - 1, status: "completed",
          message: [{ type: "final_answer", content: `History answer ${turn}` }] },
      ]);
      const workbench = id === 43
        ? { workbench_config: { schema_version: 4, mode: "generic_chat", agent_mounts: [], skill_mounts: [] } }
        : {};
      await route.fulfill({ json: { code: 0, data: [{
        ...histories.find((history) => history.conversation_id === id),
        ...workbench, message, next_cursor: next,
      }] } });
    });
  });

  await contract.step(contract.expectedIds("steps")[0], async () => {
    for (const [route, id] of [["newchat", 42], ["workbench", 43]] as const) {
      await page.goto(`${base}/zh/${route}?conversation_id=${id}`);
      await expect(answer(105)).toBeVisible();
      await expect(answer(85)).toHaveCount(0);
      await expect(tick(66)).toHaveCount(1);
      await expect(tick(65)).toHaveCount(0);
      await expect(earlier()).toHaveCount(1);
      expect(reads.filter(([conversation]) => conversation === id)).toEqual([[id, null]]);
      // Use an upward scroll from the bottom instead of triggering pagination on mount.
      await viewport.evaluate((node) => { node.scrollTop = node.scrollHeight; });
      await expect(latest).toBeHidden();
      for (const boundary of [86, 66, 46, 26]) {
        await expect.poll(() => viewport.evaluate((node) => node.scrollTop)).toBeGreaterThan(32);
        await viewport.evaluate((node) => { node.scrollTop = 0; });
        await expect(answer(boundary - 1)).toHaveCount(1);
        await expect(answer(boundary)).toBeInViewport();
      }
      await expect(answer(105)).toHaveCount(1);
      await expect(tick(13)).toHaveCount(1);
      await expect(tick(66)).toHaveCount(1);
      await viewport.evaluate((node) => {
        const question = node.querySelector('[data-message-id="25"]')!;
        const bounds = node.getBoundingClientRect();
        node.scrollTop += question.getBoundingClientRect().top - (bounds.top + bounds.height / 2) + 2;
      });
      await expect(tick(13)).toHaveAttribute("aria-current", "location");
      await expect(tick(13)).toBeInViewport({ ratio: 1 });
      await expect(latest).toBeVisible();
      await latest.click();
      await expect(answer(105)).toBeInViewport();
      await expect(latest).toBeHidden();
      expect(reads.filter(([conversation]) => conversation === id)).toEqual([[id, null], [id, "85"], [id, "65"], [id, "45"], [id, "25"]]);
      expect(directoryReads.filter(([conversation]) => conversation === id)).toEqual([[id, "recent"]]);
    }
  });

  await contract.step(contract.expectedIds("steps")[1], async () => {
    failNext = true;
    await viewport.evaluate((node) => { node.scrollTop = 0; });
    await expect(page.getByText("加载更早的消息失败，请重试。")).toBeVisible();
    await expect(answer(1)).toHaveCount(0);
    await expect(answer(6)).toHaveCount(1);
    await expect(answer(105)).toHaveCount(1);
    await earlier().click();
    await expect(answer(1)).toHaveCount(1);
    await expect(earlier()).toHaveCount(0);
    expect(reads.filter(([conversation]) => conversation === 43)).toEqual([
      [43, null], [43, "85"], [43, "65"], [43, "45"], [43, "25"], [43, "5"], [43, "5"],
    ]);
  });

  const [paged, retried] = contract.expectedIds("assertions");
  await contract.assertion(paged, async () => {
    expect(reads).toEqual([
      [42, null], [42, "85"], [42, "65"], [42, "45"], [42, "25"],
      [43, null], [43, "85"], [43, "65"], [43, "45"], [43, "25"], [43, "5"], [43, "5"],
    ]);
    await expect(answer(105)).toHaveCount(1);
    expect(state.writes).toEqual([]);
  });
  await contract.assertion(retried, async () => {
    await expect(answer(1)).toHaveCount(1);
    await expect(earlier()).toHaveCount(0);
  });
});
