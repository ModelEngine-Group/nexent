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
  const submissions: { conversation_id: number; query: string; history: unknown }[] = [];
  const acceptedSubmissions = new Map<number, (typeof submissions)[number]>();
  const followUpReply = "Reply to the follow-up";
  let pageHistoryWindow = false;
  const base = process.env.NEXENT_BASE_URL ?? "http://localhost:3031";
  const viewport = page.locator("[data-conversation-history-viewport]");
  const review = page.locator("[data-conversation-question-window]");
  const composer = page.getByRole("textbox", { name: "对话输入", exact: true });
  const question = (turn: number) => page.getByRole("button", { name: `跳转到：Directory question ${turn}`, exact: true });
  const directory = page.getByRole("navigation", { name: "问题目录", exact: true });
  const openEarlierQuestion = async () => {
    if (!(await question(21).count())) {
      const loadEarlier = directory.getByRole("button", { name: "加载更早的问题" });
      await expect(loadEarlier).toBeEnabled();
      // Paging may detach the control as soon as scrolling brings it into view.
      await loadEarlier.evaluate((button) => (button as HTMLButtonElement).click());
    }
    await question(21).click();
  };
  const range = (start: number, length: number) => Array.from({ length }, (_, offset) => start + offset);
  let state: Awaited<ReturnType<typeof prepareWorkbench>>;

  await contract.precondition(contract.expectedIds("preconditions")[0], async () => {
    state = await prepareWorkbench(page, 1, { histories });
    await mockAgentChatDiscovery(page, [{
      id: "7", agent_id: 7, name: "Directory Agent", display_name: "Directory Agent",
      is_available: true, is_main_agent: true, current_version_no: 1,
      model_ids: [1], model_names: ["Fixture Model"],
    }]);
    await page.route(/\/api\/conversation\/(42|43)\/model_preferences$/, (route) =>
      route.fulfill({ json: { code: 0, data: { selected_model_id: 1 } } })
    );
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
      const olderWindow = url.searchParams.get("cursor") === "window-older";
      const newerWindow = url.searchParams.get("newer_cursor") === "window-newer";
      const target = url.searchParams.get("around_message_id");
      const limit = url.searchParams.get("turn_limit");
      const historyRead = olderWindow ? `window-older:${limit}` : newerWindow ? `window-newer:${limit}` : `history:${limit}`;
      reads.push(`${id}:${target ? `jump:${target}` : historyRead}`);
      const followUp = target || olderWindow || newerWindow
        ? undefined
        : acceptedSubmissions.get(Number(id));
      const turns = olderWindow ? range(1, 16)
        : newerWindow ? range(26, 20)
        : target ? range(17, 9)
        : followUp ? range(62, 19) : range(61, 20);
      const message = turns.flatMap((turn) => [
        { message_id: turn * 2 - 1, role: "user", message_index: (turn - 1) * 2, message: `Directory question ${turn}` },
        { message_id: turn * 2, role: "assistant", message_index: turn * 2 - 1, status: "completed",
          message: [{ type: "final_answer", content: `Directory answer ${turn}` }] },
      ]);
      if (followUp) {
        message.push(
          { message_id: 161, role: "user", message_index: 160, message: followUp.query },
          { message_id: 162, role: "assistant", message_index: 161, status: "completed",
            message: [{ type: "final_answer", content: followUpReply }] },
        );
      }
      const workbench = id === "43"
        ? { workbench_config_version: 1, workbench_config: { schema_version: 4, mode: "generic_chat", model_id: 1, agent_mounts: [], skill_mounts: [] } }
        : {};
      const cursors = target ? (pageHistoryWindow ? { next_cursor: "window-older", newer_cursor: "window-newer" } : {})
        : olderWindow ? { next_cursor: null }
        : newerWindow ? { newer_cursor: null } : { next_cursor: "history-older" };
      return route.fulfill({ json: { code: 0, data: [{
        ...histories.find((history) => history.conversation_id === Number(id)),
        ...workbench, ...cursors, message,
      }] } });
    });
  });

  const surfaces = [["newchat", 42], ["workbench", 43]] as const;
  await contract.step(contract.expectedIds("steps")[0], async () => {
    await page.setViewportSize({ width: 1280, height: 900 });
    for (const [route, id] of surfaces) {
      await page.goto(`${base}/zh/${route}?conversation_id=${id}`);
      await expect(viewport.getByText("Directory answer 80", { exact: true })).toBeVisible();
      await expect(question(80)).toHaveCount(1);
      await expect(question(21)).toHaveCount(0);
      const railScroller = directory.locator('[data-slot="question-directory-scroll"]');
      await railScroller.evaluate((node) => { node.scrollTop = node.scrollHeight; });
      const scrollTop = () => railScroller.evaluate((node) => node.scrollTop);
      const fade = () => railScroller.evaluate((node) => getComputedStyle(node).maskImage);
      const bottom = await scrollTop();
      expect(bottom).toBeGreaterThan(24);
      const bounds = (await railScroller.boundingBox())!;
      const tickBounds = (await question(80).boundingBox())!;
      expect(bounds.height / tickBounds.height).toBeGreaterThanOrEqual(39);
      expect(bounds.height / tickBounds.height).toBeLessThanOrEqual(40);
      await expect.poll(fade).toContain("12px");
      await expect.poll(fade).not.toContain("calc(100% - 12px)");
      const scrollX = bounds.x + bounds.width - 2;
      expect(scrollX).toBeGreaterThan(tickBounds.x + tickBounds.width);
      await page.mouse.move(scrollX, bounds.y + bounds.height / 2);
      await page.mouse.wheel(0, -Math.ceil((bottom - 24) / 2));
      await expect.poll(scrollTop).toBeLessThan(bottom);
      await expect.poll(fade).toContain("calc(100% - 12px)");
      await page.mouse.wheel(0, -bottom);
      await expect(question(21)).toHaveCount(1);
      await expect(page.getByRole("tooltip")).toHaveCount(0);
      expect(reads.filter((read) => read.startsWith(`${id}:preview`))).toEqual([]);
      await railScroller.evaluate((node) => { node.scrollTop = 0; });
      await expect.poll(fade).toMatch(/0px, .*calc\(100% - 12px\)/);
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
    await expect(composer).toBeVisible();
    await composer.fill("Draft while reading");
    await expect(review).toBeVisible();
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
    await expect(composer).toHaveValue("Draft while reading");
    await expect(latest).toBeHidden();
  });

  const navigationReads = [...reads];
  await contract.step(contract.expectedIds("steps")[2], async () => {
    let pendingResponse: Promise<boolean>;
    const rejection = "Run rejected by the fixture";
    const sending = page.getByRole("status").filter({ hasText: /^正在发送$/ });
    await page.route("**/api/agent/run", async (route) => {
      const body = route.request().postDataJSON();
      submissions.push(body);
      if (!(await pendingResponse)) {
        await route.fulfill({ status: 409, json: { detail: rejection } });
        return;
      }
      acceptedSubmissions.set(body.conversation_id, body);
      await route.fulfill({
        contentType: "text/event-stream",
        headers: { conversation_id: String(body.conversation_id) },
        body: `data: ${JSON.stringify({ type: "final_answer", content: followUpReply })}\n\n`,
      });
    });

    for (const [route, id] of surfaces) {
      const readStart = reads.length;
      await page.goto(`${base}/zh/${route}?conversation_id=${id}`);
      await expect(viewport.getByText("Directory answer 80", { exact: true })).toBeVisible();
      await openEarlierQuestion();
      await expect(review.getByText("Directory question 21", { exact: true })).toBeInViewport();
      await expect(composer).toBeVisible();
      const followUp = `Follow-up for ${id}`;
      const optimisticMessage = viewport.getByText(followUp, { exact: true });
      const send = page.getByRole("button", { name: "发送", exact: true });
      const initialSubmissions = submissions.length;
      await composer.fill("   ");
      await expect(send).toBeDisabled();
      await composer.press("Enter");
      await expect(review).toBeVisible();
      expect(submissions).toHaveLength(initialSubmissions);
      await composer.fill(followUp);
      await expect(send).toBeEnabled();
      await expect(review).toBeVisible();
      const historyReads = () => reads.slice(readStart).filter((read) => /:(history|jump):/.test(read));
      expect(historyReads()).toEqual([`${id}:history:20`, `${id}:jump:41`]);

      for (const accepted of [false, true]) {
        const response = Promise.withResolvers<boolean>();
        pendingResponse = response.promise;
        const attempts = submissions.length;
        const historyReadCount = historyReads().length;
        try {
          if (route === "newchat") await composer.press("Enter");
          else await send.click();
          await expect.poll(() => submissions.length).toBe(attempts + 1);
          await expect(review).toHaveCount(0, { timeout: 2000 });
          await expect(optimisticMessage).toBeInViewport();
          await expect(sending).toBeVisible();
          await expect(viewport.getByText(followUpReply, { exact: true })).toHaveCount(0);
          expect(historyReads()).toHaveLength(historyReadCount);
        } finally {
          response.resolve(accepted);
        }
        await expect(sending).toHaveCount(0);
        if (accepted) {
          await expect(viewport.getByText(followUpReply, { exact: true })).toBeInViewport();
        } else {
          await expect(page.getByRole("alert")).toContainText(rejection);
          await expect(review).toHaveCount(0);
          await expect(optimisticMessage).toHaveCount(0);
          await expect(composer).toHaveValue(followUp);
          await expect(send).toBeEnabled();
        }
        expect([[], [`${id}:history:20`]]).toContainEqual(historyReads().slice(historyReadCount));
        if (!accepted) {
          await openEarlierQuestion();
          await expect(review.getByText("Directory question 21", { exact: true })).toBeInViewport();
          await expect(composer).toHaveValue(followUp);
        }
      }
    }
  });

  const windowReadStart = reads.length;
  await contract.step(contract.expectedIds("steps")[3], async () => {
    pageHistoryWindow = true;
    await page.goto(`${base}/zh/workbench?conversation_id=43`);
    await openEarlierQuestion();
    await expect(review.getByText("Directory question 21", { exact: true })).toBeInViewport();
    const scrollToEdge = (edge: "top" | "bottom", messageId: string) =>
      review.evaluate((node, { edge, messageId }) => {
        node.scrollTop = edge === "top" ? 0 : node.scrollHeight;
        return node.querySelector(`[data-message-id="${messageId}"]`)!.getBoundingClientRect().top;
      }, { edge, messageId });
    const earlier = review.getByRole("button", { name: "加载更早的消息", exact: true });
    const newer = review.getByRole("button", { name: "加载更新的消息", exact: true });

    const first = review.locator('[data-message-id="33"]');
    const top = await scrollToEdge("top", "33");
    await expect(review.getByText("Directory question 1", { exact: true })).toHaveCount(1);
    await expect(earlier).toHaveCount(0);
    await expect.poll(async () => Math.abs((await first.boundingBox())!.y - top)).toBeLessThan(3);

    const last = review.locator('[data-message-id="50"]');
    const bottom = await scrollToEdge("bottom", "50");
    await expect(review.getByText("Directory answer 45", { exact: true })).toHaveCount(1);
    await expect(newer).toHaveCount(0);
    await expect.poll(async () => Math.abs((await last.boundingBox())!.y - bottom)).toBeLessThan(3);
    await expect(review.getByText("Directory question 21", { exact: true })).toHaveCount(1);
    await expect(viewport).toBeHidden();
    await expect(composer).toBeVisible();
  });

  const [independent, jumped, continued, paged] = contract.expectedIds("assertions");
  await contract.assertion(independent, () => {
    for (const [, id] of surfaces) {
      expect(navigationReads.filter((read) => read.startsWith(`${id}:directory`))).toEqual([
        `${id}:directory:recent`, `${id}:directory:older`,
      ]);
      expect(navigationReads.filter((read) => read.startsWith(`${id}:preview`))).toEqual([`${id}:preview:41`]);
    }
  });
  await contract.assertion(jumped, () => {
    expect(navigationReads.filter((read) => read.includes(":jump:"))).toEqual(["43:jump:41"]);
    expect(navigationReads.filter((read) => read.includes(":history:"))).toEqual(["42:history:20", "43:history:20"]);
    expect(state.writes).toEqual([]);
  });
  await contract.assertion(continued, () => {
    expect(submissions.map(({ conversation_id, query }) => [conversation_id, query])).toEqual([
      [42, "Follow-up for 42"], [42, "Follow-up for 42"],
      [43, "Follow-up for 43"], [43, "Follow-up for 43"],
    ]);
    for (const { history } of submissions) {
      const context = JSON.stringify(history);
      expect(context).toContain("Directory question 80");
      expect(context).not.toContain("Directory question 21");
    }
  });
  await contract.assertion(paged, () => {
    expect(reads.slice(windowReadStart).filter((read) => /:(history|jump|window-older|window-newer):/.test(read))).toEqual([
      "43:history:20", "43:jump:41", "43:window-older:20", "43:window-newer:20",
    ]);
    expect(submissions).toHaveLength(4);
    expect(state.writes).toEqual([]);
  });
});
