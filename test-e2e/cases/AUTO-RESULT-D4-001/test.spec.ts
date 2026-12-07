// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";

journey("AUTO-RESULT-D4-001", async ({ page, contract }) => {
  let runRequests = 0;
  let detailRequests = 0;
  let failNext = false;
  const writes: string[] = [];
  const base = process.env.NEXENT_BASE_URL || "http://localhost:3031";
  const identity = { id: "task-fixture-user", tenantId: "task-fixture-tenant", email: "fixture@nexent.test", role: "SPEED" };
  const title = "Result expansion fixture";
  const output = "RESULT_EXPANSION_BROWSER_OK";
  const task = {
    task_id: 31, conversation_id: 41, agent_id: 1, title,
    agent_name: "Fixture agent", status: "PAUSED", last_run_status: "SUCCEEDED",
    schedule_config: { mode: "RECURRING", rule_type: "INTERVAL", interval_seconds: 60,
      start_at: "2026-10-21T00:00:00Z", timezone: "Asia/Shanghai" },
  };
  const row = () => page.getByRole("row").filter({ hasText: title });
  const eye = () => row().getByRole("button", { name: /查看结果|折叠结果/ });
  const result = () => page.getByText(output, { exact: true });
  await contract.precondition(contract.expectedIds("preconditions")[0], async () => {
    await page.context().addCookies([{
      name: "nexent_token_expires_at", value: String(Math.floor(Date.now() / 1000) + 3600), url: base,
    }]);
    await page.addInitScript((user) => localStorage.setItem("user_info", JSON.stringify(user)), identity);
    page.on("request", (request) => {
      const pathname = new URL(request.url()).pathname;
      const method = request.method();
      if (pathname.startsWith("/api/") && !["GET", "HEAD", "OPTIONS"].includes(method)) writes.push(pathname);
    });
    await page.route("**/api/**", async (route) => route.fulfill({ json: {} }));
    await page.route("**/api/groups/list", async (route) => route.fulfill({ json: { data: [], total: 0 } }));
    await page.route("**/api/tenant_config/deployment_version", async (route) => route.fulfill({
      json: { deployment_version: "speed", app_version: "test", status: "success" },
    }));
    await page.route("**/api/user/current_user_info", async (route) => {
      await route.fulfill({ json: { data: { user: {
        user_id: identity.id, tenant_id: identity.tenantId,
        user_email: identity.email, user_role: identity.role, auth_provider: "local",
        group_ids: [], permissions: [], accessiblePages: ["/", "/agent-tasks"],
      } } } });
    });
    await page.route("**/api/agent/automations**", async (route) => {
      expect(route.request().method()).toBe("GET");
      const isRuns = new URL(route.request().url()).pathname.endsWith("/31/runs");
      if (isRuns) {
        runRequests += 1;
        if (failNext) {
          failNext = false;
          await route.fulfill({ status: 429, json: { message: "controlled temporary throttling" } });
          return;
        }
      }
      await route.fulfill({ json: { code: 0, data: { items: isRuns
        ? [{ run_id: 51, task_id: 31, status: "SUCCEEDED", trigger_type: "MANUAL", assistant_message_id: 61 }]
        : [task], total: 1, page: 1, page_size: isRuns ? 1 : 20 } } });
    });
    await page.route("**/api/conversation/41", async (route) => {
      expect(route.request().method()).toBe("GET");
      detailRequests += 1;
      await route.fulfill({ json: { code: 0, data: [{ conversation_id: 41,
        message: [{ message_id: 61, role: "assistant", message: output }] }] } });
    });
    await page.goto(new URL("/zh/agent-tasks", base).href, { waitUntil: "domcontentloaded" });
    await expect(row()).toBeVisible();
    await page.getByRole("heading", { name: "自动任务", exact: true }).click();
  });
  await contract.step(contract.expectedIds("steps")[0], async () => {
    await expect(page.getByRole("button", { name: /Expand row|Collapse row/ })).toHaveCount(0);
    await expect(page.getByRole("columnheader")).toHaveCount(7);
    await eye().click();
    await expect(result()).toBeVisible();
    expect(runRequests).toBe(1);
    expect(detailRequests).toBe(1);
    await eye().click();
    await expect(result()).toBeHidden();
    await eye().click();
    await expect(result()).toBeVisible();
    await eye().click();
    await expect(result()).toBeHidden();
    expect(runRequests).toBe(1);
    expect(detailRequests).toBe(1);
  });
  await contract.step(contract.expectedIds("steps")[1], async () => {
    await page.reload();
    await expect(row()).toBeVisible();
    failNext = true;
    await eye().click();
    await expect(page.getByText("加载运行历史失败", { exact: true })).toBeVisible();
    await eye().click();
    await eye().click();
    await expect(result()).toBeVisible();
    expect(runRequests).toBe(3);
    expect(detailRequests).toBe(3);
  });
  for (const id of contract.expectedIds("assertions")) {
    await contract.assertion(id, async () => {
      await expect(result()).toBeVisible();
      expect(runRequests).toBe(3);
      expect(detailRequests).toBe(3);
      expect(writes.filter((path) => path.includes("automations") || path.includes("/delete"))).toEqual([]);
    });
  }
});
