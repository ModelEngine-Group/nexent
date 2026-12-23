// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";
import { prepareWorkbench } from "../../infra/automation/d4/fixtures/workbench-controls";

journey("SHW-DETAIL-D4-001", async ({ page, contract }) => {
  const row = { conversation_id: 123, conversation_title: "Command details", agent_id: 7,
    create_time: Date.now(), update_time: Date.now() };
  const tool = { type: "tool", tool_name: "run_sandbox_command", content: "{}",
    tool_arguments: { content: "private-body" } };
  const units = [
    { ...tool, tool_call_id: "a" },
    { ...tool, tool_call_id: "b" },
    { type: "sandbox_execution", tool_call_id: "a", content: JSON.stringify({
      status: "success", phase: "exited", level: "docker", scope: "system", instance: "abcdef123456",
      method: "native", command: "grep", exit_code: 1, elapsed_ms: 12,
    }) },
    { type: "sandbox_execution", tool_call_id: "b",
      content: JSON.stringify({ status: "denied", phase: "not_dispatched" }) },
    { type: "final_answer", content: "Inspection complete" },
  ];
  const message = [
    { role: "user", message_id: 1, message: "Inspect", status: "completed" },
    { role: "assistant", message_id: 2, status: "completed",
      message: units.map((unit, unit_index) => ({ ...unit, unit_index })) },
  ];
  let runs = 0;
  await prepareWorkbench(page, 1, { histories: [row] });
  await page.route("**/api/tool/list?schema_version=2", route => route.fulfill({ json: [] }));
  await page.route("**/api/conversation/agent_groups**", route => route.fulfill({
    json: { code: 0, data: { items: [], pinned_items: [], included_items: [], next_cursor: null } },
  }));
  await page.route(/\/api\/conversation\/123(?:\?|$)/, route =>
    route.fulfill({ json: { code: 0, data: [{ ...row, message }] } }));
  await page.route("**/api/agent/run", route => { runs++; return route.abort(); });
  const cards = page.getByRole("button", { name: /Used tool/ });
  await contract.precondition(contract.expectedIds("preconditions")[0], async () => {
    await page.goto("/en/newchat?conversation_id=123");
    await expect(page.getByText("Inspection complete")).toBeVisible();
  });
  const inspect = async () => {
    await page.getByRole("button", { name: "2 tool calls" }).click();
    await expect(cards).toHaveCount(2);
    await cards.first().click();
    await expect(page.getByText("Docker · SYSTEM · abcdef123456")).toBeVisible();
    await expect(page.getByText("Native program · grep")).toBeVisible();
    await expect(page.getByText("Exit code")).toBeVisible();
    await expect(page.getByText("private-body", { exact: false })).toHaveCount(0);
    await cards.first().click();
    await cards.last().click();
    await expect(page.getByText("Not dispatched")).toBeVisible();
    await expect(page.getByText("Exit code")).toHaveCount(0);
  };
  await contract.step(contract.expectedIds("steps")[0], inspect);
  await contract.step(contract.expectedIds("steps")[1], async () => {
    await page.reload();
    await inspect();
  });
  await contract.assertion(contract.expectedIds("assertions")[0], async () => {
    await expect(page.getByText("private-body", { exact: false })).toHaveCount(0);
    expect(runs).toBe(0);
  });
});
