// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect } from "playwright/test";
import { mockAgentChatDiscovery, prepareWorkbench } from "../../infra/automation/d4/fixtures/workbench-controls";
import { journey } from "../../infra/automation/d4/runner/journey";

journey("CHAT-QUESTIONS-D4-001", async ({ page, contract }) => {
  const timestamp = Date.now();
  const histories = [42, 43].map((id) => ({
    conversation_id: id,
    conversation_title: `Question directory ${id}`,
    agent_id: 7,
    create_time: timestamp,
    update_time: timestamp,
  }));
  const reads: string[] = [];
  const base = process.env.NEXENT_BASE_URL ?? "http://localhost:3031";
  const viewport = page.locator("[data-conversation-history-viewport]");
  const review = page.locator("[data-conversation-question-window]");
  const question = (turn: number) => page.getByRole("button", { name: `跳转到：Directory question ${turn}`, exact: true });
  const directory = page.getByRole("navigation", { name: "问题目录", exact: true });
  const range = (start: number, length: number) => Array.from({ length }, (_, offset) => start + offset);
  let state: Awaited<ReturnType<typeof prepareWorkbench>>;

  await contract.precondition(contract.expectedIds("preconditions")[0], async () => {
    state = await prepareWorkbench(page, 1, { histories });
    await mockAgentChatDiscovery(page, [{
      id: "7", agent_id: 7, name: "Directory Agent", display_name: "Directory Agent",
      is_available: true, is_main_agent: true, current_version_no: 1, model_ids: [1],
    }]);
    await page.route(/\/api\/conversation\/(42|43)(?:\?|\/questions|$)/, async (route) => {
      const url = new URL(route.request().url());
      const [, , , id, resource, messageId] = url.pathname.split("/");
      if (resource === "questions" && messageId) {
        reads.push(`${id}:preview:${messageId}`);
        return route.fulfill({ json: { code: 0, data: { reply_excerpt: "Earlier reply preview" } } });
      }
      if (resource === "questions") {
        const older = url.searchParams.get("cursor") === "older";
        reads.push(`${id}:directory:${older ? "older" : "recent"}`);
        return route.fulfill({ json: { code: 0, data: {
          items: range(older ? 21 : 41, older ? 20 : 40).map((turn) => ({
            message_id: turn * 2 - 1, summary: `Directory question ${turn}`,
            create_time: timestamp + turn, has_attachment: false,
          })),
          next_cursor: older ? null : "older",
        } } });
      }
      const target = url.searchParams.get("around_message_id");
      reads.push(target ? `${id}:jump:${target}` : `${id}:history:${url.searchParams.get("turn_limit")}`);
      const message = range(target ? 17 : 61, target ? 9 : 20).flatMap((turn) => [
        { message_id: turn * 2 - 1, role: "user", message_index: (turn - 1) * 2, message: `Directory question ${turn}` },
        { message_id: turn * 2, role: "assistant", message_index: turn * 2 - 1, status: "completed",
          message: [{ type: "final_answer", content: `Directory answer ${turn}` }] },
      ]);
      const workbench = id === "43"
        ? { workbench_config: { schema_version: 4, mode: "generic_chat", agent_mounts: [], skill_mounts: [] } }
        : {};
      return route.fulfill({ json: { code: 0, data: [{
        ...histories.find((history) => history.conversation_id === Number(id)),
        ...workbench, message, ...(target ? {} : { next_cursor: "history-older" }),
      }] } });
    });
  });

  const surfaces = [["newchat", 42], ["workbench", 43]] as const;
  await contract.step(contract.expectedIds("steps")[0], async () => {
    for (const [route, id] of surfaces) {
      await page.goto(`${base}/zh/${route}?conversation_id=${id}`);
      await expect(viewport.getByText("Directory answer 80", { exact: true })).toBeVisible();
      await expect(question(80)).toHaveCount(1);
      await expect(question(21)).toHaveCount(0);
      const railScroller = directory.locator('[data-slot="question-directory-scroll"]');
      const railHeight = await railScroller.evaluate((node) => node.clientHeight);
      expect(railHeight).toBeGreaterThan(0);
      expect(railHeight).toBeLessThanOrEqual(240);
      await railScroller.evaluate((node) => { node.scrollTop = node.scrollHeight; });
      const scrollTop = () => railScroller.evaluate((node) => node.scrollTop);
      const bottom = await scrollTop();
      expect(bottom).toBeGreaterThan(24);
      const bounds = (await railScroller.boundingBox())!;
      const tickBounds = (await question(80).boundingBox())!;
      const scrollX = bounds.x + bounds.width - 2;
      expect(scrollX).toBeGreaterThan(tickBounds.x + tickBounds.width);
      await page.mouse.move(scrollX, bounds.y + bounds.height / 2);
      await page.mouse.wheel(0, -Math.ceil((bottom - 24) / 2));
      await expect.poll(scrollTop).toBeLessThan(bottom);
      await page.mouse.wheel(0, -bottom);
      await expect(question(21)).toHaveCount(1);
      await expect(page.getByRole("tooltip")).toHaveCount(0);
      expect(reads.filter((read) => read.startsWith(`${id}:preview`))).toEqual([]);
      await question(21).hover();
      await expect(page.getByRole("tooltip")).toContainText("Earlier reply preview");
      await expect(viewport.getByText("Directory question 21", { exact: true })).toHaveCount(0);
      expect(reads.filter((read) => read.startsWith(`${id}:history`))).toEqual([`${id}:history:20`]);
    }
  });

  await contract.step(contract.expectedIds("steps")[1], async () => {
    await expect(question(19)).toHaveCount(0);
    await question(21).click();
    await expect(review.getByText("Directory question 21", { exact: true })).toBeInViewport();
    await expect(review.getByText("Directory answer 21", { exact: true })).toBeVisible();
    await expect(review.getByText("Directory question 40", { exact: true })).toHaveCount(0);
    await expect(viewport).toBeHidden();
    await expect(question(19)).toHaveCount(1);
    await review.evaluate((node) => {
      const question = node.querySelector('[data-message-id="37"]')!;
      const bounds = node.getBoundingClientRect();
      node.scrollTop += question.getBoundingClientRect().top - (bounds.top + bounds.height / 2) + 2;
    });
    await expect(question(19)).toHaveAttribute("aria-current", "location");
    await expect(question(19)).toBeInViewport({ ratio: 1 });
    const latest = page.getByRole("button", { name: "返回最新消息", exact: true });
    await expect(page.getByText("返回当前对话", { exact: true })).toHaveCount(0);
    await expect(latest).toHaveCount(1);
    await expect(latest).toBeVisible();
    await latest.click();
    await expect(review).toHaveCount(0);
    await expect(viewport.getByText("Directory answer 80", { exact: true })).toBeInViewport();
    await expect(latest).toBeHidden();
  });

  const [independent, jumped] = contract.expectedIds("assertions");
  await contract.assertion(independent, () => {
    for (const [, id] of surfaces) {
      expect(reads.filter((read) => read.startsWith(`${id}:directory`))).toEqual([
        `${id}:directory:recent`, `${id}:directory:older`,
      ]);
      expect(reads.filter((read) => read.startsWith(`${id}:preview`))).toEqual([`${id}:preview:41`]);
    }
  });
  await contract.assertion(jumped, () => {
    expect(reads.filter((read) => read.includes(":jump:"))).toEqual(["43:jump:41"]);
    expect(reads.filter((read) => read.includes(":history:"))).toEqual(["42:history:20", "43:history:20"]);
    expect(state.writes).toEqual([]);
  });
});
