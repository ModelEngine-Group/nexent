// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { journey } from "../../infra/automation/d4/runner/journey";
import { baseUrl, installEditor, label } from "../../infra/automation/d4/fixtures/agent-editor-workflows";

journey("CHAT-TURN-METRICS-D4-001", async ({ page, contract, expect }) => {
  contract.deferCleanup(() => page.close());
  await page.context().addCookies([{
    name: "nexent_token_expires_at", url: new URL(baseUrl).origin,
    value: String(Math.floor(Date.now() / 1000) + 3600),
  }]);
  await page.addInitScript(() => localStorage.setItem("user_info", JSON.stringify({
    id: "fixture", tenantId: "fixture-tenant", email: "fixture@example.test", role: "SPEED",
  })));
  const fixture = await installEditor(page);
  const metrics = {
    schema_version: 1, run_id: "metrics-run", server_e2e_ms: 2400,
    usage: { total_tokens: 1200, input_tokens: 1000, output_tokens: 200,
      cached_input_tokens: 0, uncached_input_tokens: 1000,
      coverage: { total: "complete", input: "complete", output: "complete", cache: "complete" } },
    context: { used_tokens: 22000, window_tokens: 128000, count_source: "estimated",
      auto_compaction_enabled: true, compaction_trigger_tokens: 108000 },
    compaction: { applied_count: 2, latest: { before_tokens: 100000, after_tokens: 20000 } },
  };
  const summary = {
    status: "accepted",
    display_id: "deferred:1",
    display_scope: "turn_start",
    summary: { markdown: "Completed context summary" },
    history_tokens_before: 16000,
    history_tokens_after: 4000,
  };
  const messages: unknown[] = [];
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^\/api/, "");
    const json = (value: unknown) => route.fulfill({ json: value });
    if (path === "/user/current_user_info") {
      return json({ data: { user: { user_id: "fixture", tenant_id: "fixture-tenant",
        user_email: "fixture@example.test", user_role: "SPEED", permissions: ["agent:create"],
        accessiblePages: ["/", "/agents", "/newchat", "/workbench"] } } });
    }
    if (path === "/memory/config/load") return json({ MEMORY_SWITCH: "N" });
    if (path === "/agent/42/published") {
      return json({ ...fixture.draft, current_version_no: 1 });
    }
    if (path === "/conversation/agent_groups") return json({ code: 0, data: [] });
    if (path === "/conversation/workbench_pins") return json({ code: 0, data: { items: [], total: 0 } });
    if (path === "/conversation/generate_title") return json({ code: 0, data: "Turn metrics" });
    if (path === "/conversation/list") {
      return json({ code: 0, data: { items: [{ conversation_id: 101, conversation_title: "Turn metrics",
        agent_id: 42, create_time: Date.now(), update_time: Date.now() }], metadata: { total: 1, today: 1, last_7_days: 0, older: 0 } } });
    }
    if (path === "/conversation/101") {
      return json({ code: 0, data: [{ conversation_id: 101, conversation_title: "Turn metrics",
        agent_id: 42, chat_mode: "execution", create_time: Date.now(), runtime_metadata: {}, runtime_metadata_version: 0, message: messages }] });
    }
    if (path === "/agent/run") {
      messages.push({ role: "user", message_id: 1, message_index: 0, status: "completed", message: "Metrics, please" });
      const answer = { type: "final_answer", content: "Metrics answer" };
      const summaryFrame = (data: object) => ({ type: "history_summary", content: JSON.stringify(data) });
      messages.push({ role: "assistant", message_id: 2, message_index: 1, status: "completed",
        message: [{ type: "history_summary_display", content: JSON.stringify(summary), unit_index: 0 },
          { ...answer, unit_index: 1 }], turn_metrics: metrics });
      const frames = [{ type: "agent_new_run", content: "Metrics, please" },
        summaryFrame({ ...summary, status: "compacting", summary: undefined }), summaryFrame(summary), answer,
        summaryFrame({ ...summary, display_id: "checkpoint:2", display_in_next_turn: true }),
        { type: "turn_metrics", content: { assistant_message_id: 2, turn_metrics: metrics } },
        { type: "agent_finish", content: "" }];
      return route.fulfill({ contentType: "text/event-stream", headers: { conversation_id: "101" },
        body: frames.map((frame) => `data: ${JSON.stringify(frame)}\n\n`).join("") });
    }
    return route.fallback();
  });
  const path = `${baseUrl}/zh/newchat?thread_id=101`;
  const verify = async () => {
    await expect(page.getByText("Metrics answer", { exact: true })).toBeVisible();
    await expect(page.getByTestId("turn-server-time")).toHaveText("2.40s");
    await expect(page.getByTestId("turn-metrics")).toContainText("0%");
    const cardHeader = page.locator("summary").filter({ hasText: label("taskWindow.historySummary.title") });
    await expect(cardHeader).toHaveCount(1);
    const estimate = cardHeader.getByText("约 16,000 → 4,000 Token（−75%）", { exact: true });
    await expect(estimate).toBeVisible();
    const chevron = cardHeader.locator("svg.lucide-chevron-down");
    await expect(chevron).toBeVisible();
    await expect(chevron).toHaveCSS("rotate", "none");
    const headerBox = (await cardHeader.boundingBox())!;
    const estimateBox = (await estimate.boundingBox())!;
    const chevronBox = (await chevron.boundingBox())!;
    expect(headerBox.x + headerBox.width - chevronBox.x - chevronBox.width).toBeLessThanOrEqual(2);
    expect(chevronBox.x - estimateBox.x - estimateBox.width).toBeGreaterThanOrEqual(0);
    expect(chevronBox.x - estimateBox.x - estimateBox.width).toBeLessThanOrEqual(12);
    const summaryText = page.getByText("Completed context summary", { exact: true });
    await expect(summaryText).toBeHidden();
    await chevron.click();
    await expect(summaryText).toBeVisible();
    await expect(chevron).toHaveCSS("rotate", "180deg");
    await cardHeader.press("Enter");
    await expect(summaryText).toBeHidden();
    await expect(chevron).toHaveCSS("rotate", "none");
    await page.getByTestId("turn-metrics").click();
    await expect(page.getByText("1,200", { exact: true })).toBeVisible();
    await expect(page.getByTestId("turn-compaction")).toHaveCount(0);
    await expect(page.getByText("80%", { exact: false })).toHaveCount(0);
  };
  await contract.precondition(contract.expectedIds("preconditions")[0], async () => {
    expect((await page.request.get(baseUrl)).ok()).toBe(true);
  });
  await contract.step(contract.expectedIds("steps")[0], async () => {
    await page.goto(`${baseUrl}/zh/newchat?agent_id=42`);
    const send = page.getByRole("button", { name: label("chat.composer.send"), exact: true });
    await expect(send).toBeVisible();
    await page.getByRole("textbox").last().fill("Metrics, please");
    await send.click();
    await verify();
    await page.goto(path);
    await verify();
    await page.getByTestId("turn-metrics").click();
    messages.push(
      { role: "user", message_id: 3, message_index: 2, status: "completed", message: "Follow-up" },
      { role: "assistant", message_id: 4, message_index: 3, status: "completed",
        message: [{ type: "final_answer", content: "Compacted answer", unit_index: 0 }],
        turn_metrics: { ...metrics, run_id: "compacted-run",
          usage: { ...metrics.usage, cached_input_tokens: null, uncached_input_tokens: null,
            coverage: { ...metrics.usage.coverage, cache: "unknown" } },
          compaction: { applied_count: 1, latest: { before_tokens: 100000, after_tokens: 20000 } } } },
      { role: "user", message_id: 5, message_index: 4, status: "completed", message: "Legacy question" },
      { role: "assistant", message_id: 6, message_index: 5, status: "completed",
        message: [{ type: "final_answer", content: "Legacy answer", unit_index: 0 },
          { type: "history_summary", unit_index: 1, content: JSON.stringify({
            summary: { markdown: "Legacy context summary" }, covered_through_message_id: 6,
          }) }] },
    );
    await page.reload();
    const legacy = page.locator('[data-slot="aui_assistant-message-root"]').filter({ hasText: "Legacy answer" });
    await expect(legacy.getByText("Legacy answer", { exact: true })).toBeVisible();
    await expect(legacy.getByTestId("turn-metrics")).toHaveCount(0);
    const legacyHeader = legacy.locator("summary").filter({ hasText: label("taskWindow.historySummary.title") });
    await expect(legacyHeader).toBeVisible();
    await expect(legacyHeader).not.toContainText("Token");
    await expect(legacyHeader.locator("svg.lucide-chevron-down")).toBeVisible();
    await legacyHeader.press("Enter");
    await expect(legacy.getByText("Legacy context summary", { exact: true })).toBeVisible();
    const compacted = page.locator('[data-slot="aui_assistant-message-root"]').filter({ hasText: "Compacted answer" });
    const trigger = compacted.getByTestId("turn-metrics");
    await expect(compacted.locator("summary")).toHaveCount(0);
    await expect(trigger).toContainText(label("chat.tokenUsage.unknown"));
    await trigger.click();
    await expect(page.getByTestId("turn-compaction")).toHaveCount(0);
  });
  for (const id of contract.expectedIds("assertions")) {
    await contract.assertion(id, async () => {
      await expect(page.getByText("Metrics answer", { exact: true })).toHaveCount(1);
      const original = page.locator('[data-slot="aui_assistant-message-root"]').filter({ hasText: "Metrics answer" });
      await expect(original.getByTestId("turn-server-time")).toHaveText("2.40s");
    });
  }
});
