// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { journey } from "../../infra/automation/d4/runner/journey";
import type { Page } from "playwright/test";
import { prepareWorkbench } from "../../infra/automation/d4/fixtures/workbench-controls";

async function prepareQueuedFirstTurn(
  page: Page,
  entry: "newchat" | "workbench",
  reply: (answer: string) => string,
) {
  await prepareWorkbench(page, 1, { reasoning: true });
  const preferenceWrites: string[] = [];
  const conversationId = entry === "newchat" ? 1306 : 1307;
  let activeId = conversationId;
  const title = "Title before admission";
  const runs: Array<{
    model_id: number;
    conversation_id?: number;
    agent_id?: number;
    workbench?: unknown;
  }> = [];
  const receipts: string[] = [];
  const earlyReads: string[] = [];
  let submissionKey = "";
  let queued = true;
  let selectionReads = 0;
  await page.route(
    /\/api\/conversation\/\d+\/model_preferences(?:\/\d+)?$/,
    (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      if (request.method() !== "GET") preferenceWrites.push(path);
      else if (queued) earlyReads.push(path);
      else if (
        path ===
        "/api/conversation/" + conversationId + "/model_preferences"
      )
        selectionReads++;
      return route.fulfill({
        json: {
          data: path.endsWith("model_preferences")
            ? {
                selected_model_id: queued ? null : runs.at(-1)?.model_id,
                model_parameter_preferences: {},
              }
            : {
                config_revision: 1,
                parameter_values: {},
                defaults: {},
                field_specs: [],
                issues: [],
              },
        },
      });
    },
  );
  await page.route("**/api/agent/run", async (route) => {
    runs.push(route.request().postDataJSON());
    const first = runs.length === 1;
    if (!first && !runs.at(-1)?.conversation_id) activeId = 1308;
    if (first) submissionKey = route.request().headers()["idempotency-key"];
    await route.fulfill({
      contentType: "text/event-stream",
      headers: {
        conversation_id: String(activeId),
        ...(first
          ? { "X-Conversation-Title-Managed": "true", run_id: "a".repeat(32) }
          : {}),
      },
      body: reply("Queued answer " + runs.length),
    });
  });
  await page.route("**/api/agent/run/submission", (route) => {
    receipts.push(route.request().headers()["idempotency-key"]);
    return route.fulfill({
      json: {
        conversation_id: activeId,
        run_id: "a".repeat(32),
        title,
        status: queued ? "queued" : "admitted",
      },
    });
  });
  await page.route(/\/api\/conversation\/130[678](?:\?|$)/, (route) =>
    route.fulfill({
      json: {
        code: 0,
        data: [
          {
            conversation_id: Number(new URL(route.request().url()).pathname.split("/").pop()),
            conversation_title: title,
            agent_id: 7,
            first_turn_pending: queued,
            workbench_config: runs[0]?.workbench ?? null,
            workbench_config_version: entry === "workbench" ? 1 : 0,
            chat_mode: "execution",
            message: [],
          },
        ],
      },
    }),
  );
  const base = process.env.NEXENT_BASE_URL ?? "http://localhost:3031";
  await page.goto(
    base + (entry === "newchat" ? "/zh/newchat?agent_id=7" : "/zh/workbench"),
  );
  // Playwright fulfills a complete response at once. Expose the real request
  // and its response headers immediately, holding only the first answer bytes.
  await page.evaluate(() => {
    const original = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const response = await original(input, init);
      if (response.headers.get("X-Conversation-Title-Managed") !== "true")
        return response;
      window.fetch = original;
      const stream = new ReadableStream({
        start(controller) {
          window.addEventListener(
            "fixture-admitted",
            async () => {
              controller.enqueue(new Uint8Array(await response.arrayBuffer()));
              controller.close();
            },
            { once: true },
          );
        },
      });
      return new Response(stream, { headers: response.headers });
    };
  });
  return {
    conversationId,
    runs,
    receipts,
    earlyReads,
    preferenceWrites,
    submissionKey: () => submissionKey,
    selectionReads: () => selectionReads,
    async admit() {
      queued = false;
      await page.evaluate(() =>
        window.dispatchEvent(new Event("fixture-admitted")),
      );
    },
  };
}

journey("CHAT-MODEL-CONTROLS-D4-004", async ({ page, contract, expect }) => {
  const reply = (answer: string) =>
    [
      { type: "final_answer", content: answer, unit_index: 0 },
      { type: "done", content: "" },
    ]
      .map((event) => "data: " + JSON.stringify(event) + "\n\n")
      .join("");
  const chat = await prepareQueuedFirstTurn(page, "newchat", reply);
  await contract.precondition(
    contract.expectedIds("preconditions")[0],
    async () => {
      const trigger = page.locator('[data-slot="model-selector-trigger"]');
      await expect(trigger).toContainText("Fixture Model");
      await trigger.click();
      await expect(
        page.getByRole("option", { name: "Automatic Model", exact: true }),
      ).toBeVisible();
      await trigger.click();
    },
  );
  for (const [index, entry] of (["newchat", "workbench"] as const).entries()) {
    await contract.step(contract.expectedIds("steps")[index], async () => {
      const tab = index === 0 ? page : await page.context().newPage();
      if (index) contract.deferCleanup(async () => tab.close());
      const pending = index
        ? await prepareQueuedFirstTurn(tab, entry, reply)
        : chat;
      await contract.assertion(
        contract.expectedIds("assertions")[index],
        async () => {
          const selector = tab.locator('[data-slot="model-selector-trigger"]');
          const editor = tab.getByRole("textbox", {
            name: "对话输入",
            exact: true,
          });
          const submit = tab.getByRole("button", { name: "发送", exact: true });
          await expect(selector).toContainText("Fixture Model");
          await selector.click();
          await tab
            .locator('[data-slot="model-selector-content"]')
            .getByText("Automatic Model", { exact: true })
            .click();
          await expect(selector).toContainText("Automatic Model");
          await editor.fill("First turn with an explicit model");
          await submit.click();

          // The title already exists. A second queued receipt proves it did not
          // terminate configuration tracking before the worker admitted the turn.
          await expect
            .poll(() => pending.receipts.length)
            .toBeGreaterThanOrEqual(2);
          expect(pending.runs).toHaveLength(1);
          expect(pending.runs[0].model_id).toBe(3);
          expect(pending.runs[0]).not.toHaveProperty("conversation_id");
          if (entry === "workbench")
            expect(pending.runs[0].workbench).toBeDefined();
          else expect(pending.runs[0].agent_id).toBe(7);
          expect(pending.submissionKey()).toMatch(/^first-[a-f0-9]{32}$/);
          expect(new Set(pending.receipts)).toEqual(
            new Set([pending.submissionKey()]),
          );
          const currentId = () => new URL(tab.url()).searchParams.get("conversation_id");
          await expect.poll(currentId).toBe(String(pending.conversationId));
          await expect(selector).toBeDisabled();
          await expect(
            tab.getByRole("button", { name: "停止生成", exact: true }),
          ).toBeEnabled();
          await expect(selector).toContainText("Automatic Model");
          expect(pending.earlyReads).toEqual([]);
          expect(pending.preferenceWrites).toEqual([]);

          await pending.admit();
          await expect(
            tab.getByText("Queued answer 1", { exact: true }),
          ).toBeVisible();
          await expect.poll(() => pending.selectionReads()).toBeGreaterThan(0);
          await expect(selector).toContainText("Automatic Model");
          await editor.fill("Second turn with the saved model");
          await submit.click();
          await expect(
            tab.getByText("Queued answer 2", { exact: true }),
          ).toBeVisible();
          expect(pending.runs).toHaveLength(2);
          expect(currentId()).toBe(String(pending.conversationId));
          expect(pending.selectionReads()).toBe(1);
          expect(pending.runs[1]).toMatchObject({
            conversation_id: pending.conversationId,
            model_id: 3,
          });
          expect(pending.earlyReads).toEqual([]);
          expect(pending.preferenceWrites).toEqual([]);

          // Reload the browser's actual URL, without supplying a history ID.
          await tab.reload();
          await expect(selector).toContainText("Automatic Model");
          expect(currentId()).toBe(String(pending.conversationId));
          expect(new URL(tab.url()).pathname).toMatch(new RegExp("/" + entry + "$"));
          expect(pending.runs).toHaveLength(2);
          expect(pending.preferenceWrites).toEqual([]);

          if (entry === "newchat") {
            await tab.getByRole("button", { name: "新对话", exact: true }).click();
            await expect(selector).toContainText("Fixture Model");
            await selector.click();
            await tab.getByRole("option", { name: "Automatic Model", exact: true }).click();
            await editor.fill("First turn after leaving history");
            await editor.press("Enter");
            await expect(tab.getByText("Queued answer 3", { exact: true })).toBeVisible();
            expect(pending.runs).toHaveLength(3);
            expect(pending.runs[2].model_id).toBe(3);
            expect(pending.runs[2]).not.toHaveProperty("conversation_id");
            await expect(selector).toContainText("Automatic Model");
          }
        },
      );
    });
  }
});
