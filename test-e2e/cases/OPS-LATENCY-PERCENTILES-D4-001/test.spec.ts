// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { expect } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";

journey("OPS-LATENCY-PERCENTILES-D4-001", async ({ page, contract }) => {
  const baseURL = process.env.NEXENT_BASE_URL ?? "http://127.0.0.1:3000";
  const user = {
    user_id: "latency-operator",
    tenant_id: "a",
    user_email: "ops@nexent.test",
    user_role: "SU",
    roles: ["SU"],
    group_ids: [],
    permissions: ["ops.dashboard:read", "resource.inventory:read"],
    accessiblePages: ["ops-dashboard"],
  };
  await page.clock.setFixedTime(new Date("2026-12-14T12:00:00Z"));
  await page.setViewportSize({ width: 1600, height: 960 });
  await page.context().addCookies([
    {
      url: baseURL,
      name: "nexent_token_expires_at",
      value: String(
        Math.max(Date.now(), new Date("2026-12-14T12:00:00Z").getTime()) /
          1000 +
          3600,
      ),
    },
  ]);
  await page.addInitScript(() =>
    localStorage.setItem(
      "user_info",
      JSON.stringify({ id: "latency-operator", tenantId: "a", role: "SU" }),
    ),
  );
  const requests: Record<string, string>[] = [];
  const values = { sample_count: 2, p50_ms: 10, p95_ms: 20, p99_ms: 30 };
  const empty = { sample_count: 0, p50_ms: null, p95_ms: null, p99_ms: null };
  await page.route("**/api/**", async (route) => {
    const { pathname, searchParams } = new URL(route.request().url());
    const tenant = searchParams.get("tenant_id");
    let json: unknown = { data: [] };
    switch (pathname) {
      case "/api/user/current_user_info":
        json = { data: { user } };
        break;
      case "/api/platform/quota/overview":
        json = { tenants: [] };
        break;
      case "/api/tenant_config/deployment_version":
        json = {
          deployment_version: "enterprise",
          app_version: "test",
          status: "success",
        };
        break;
      case "/api/ops/scope":
        json = {
          data: { tenant_id: tenant, scope: tenant ? "tenant" : "all_tenants" },
        };
        break;
      case "/api/tenants/tenant-list":
        json = {
          data: [{ tenant_id: "a", tenant_name: "测试租户" }],
          total: 1,
          page: 1,
          page_size: 100,
        };
        break;
      case "/api/ops/resources":
        json = {
          data: {
            items: [
              { tenant_id: "a", kind: "model", id: 31, name: "测试模型" },
            ],
            total: 1,
          },
        };
        break;
      case "/api/ops/v1/monitoring/mcp-tools/overview":
        json = { data: { calls_trend: [] } };
        break;
      case "/api/ops/v1/monitoring/mcp-tools/catalog":
        json = { data: [] };
        break;
      case "/api/ops/v1/monitoring/skills/summary":
        json = { data: { current_skill_count: 0 } };
        break;
      case "/api/ops/v1/monitoring/models/summary":
        json = {
          data: { request_count: null, total_tokens: null, error_rate: null },
        };
        break;
      case "/api/ops/v1/monitoring/models":
        json = { data: { items: [], total: 0 } };
        break;
      case "/api/ops/v1/monitoring/latency-percentiles":
        expect(route.request().method()).toBe("GET");
        requests.push(Object.fromEntries(searchParams));
        json = {
          data: {
            summary: values,
            days: [
              {
                statistic_date: searchParams.get("start_date"),
                has_facts: true,
                ...values,
              },
              {
                statistic_date: searchParams.get("end_date"),
                has_facts: false,
                ...empty,
              },
            ],
          },
        };
        break;
    }
    await route.fulfill({ json });
  });
  const choose = async (label: string, value: string) => {
    await page.getByRole("combobox", { name: label, exact: true }).click();
    await page
      .locator(".ant-select-dropdown:visible .ant-select-item-option")
      .getByText(value, { exact: true })
      .click();
  };
  const panel = () =>
    page.getByRole("region", { name: "耗时分位数", exact: true });

  contract.deferCleanup(async () => page.close());
  await contract.precondition(
    contract.expectedIds("preconditions")[0],
    async () => {
      await page.goto(new URL("/zh/ops/dashboard", baseURL).href);
      await expect(
        page.getByRole("heading", { name: "运维看板" }),
      ).toBeVisible();
    },
  );
  const [overview, drilldown, modelScope] = contract.expectedIds("steps");
  await contract.step(overview, async () => {
    await choose("租户", "测试租户");
    await page.getByText("近一个月", { exact: true }).click();
    await expect
      .poll(() => requests.at(-1))
      .toMatchObject({
        tenant_id: "a",
        metric: "agent_duration",
        start_date: "2026-11-15",
        end_date: "2026-12-14",
      });
    await expect(
      panel().getByText("10 毫秒", { exact: true }).first(),
    ).toBeVisible();
  });
  await contract.step(drilldown, async () => {
    await choose("耗时分位数", "模型首 Token 耗时");
    await panel().getByRole("button", { name: "查看对应资源监控" }).click();
    await expect(
      page.getByRole("tab", { name: "模型", exact: true }),
    ).toHaveAttribute("aria-selected", "true");
    await expect
      .poll(() => requests.at(-1))
      .toMatchObject({
        tenant_id: "a",
        metric: "model_ttft",
        start_date: "2026-11-15",
        end_date: "2026-12-14",
      });
  });
  await contract.step(modelScope, async () => {
    await choose("模型", "测试模型");
    await expect.poll(() => requests.at(-1)).toMatchObject({ model_id: "31" });
    await panel().getByText("按日分位数", { exact: true }).last().click();
    const gap = panel().getByRole("row", { name: /2026-12-14/ });
    await expect(gap.getByRole("cell")).toHaveText(["—", "—", "—", "—"]);
  });
  const [defaultAssertion, navigationAssertion, scopedAssertion] =
    contract.expectedIds("assertions");
  await contract.assertion(defaultAssertion, async () => {
    expect(requests.some((query) => query.metric === "agent_duration")).toBe(
      true,
    );
    await expect(
      panel().getByText("有效样本", { exact: true }).first(),
    ).toBeVisible();
  });
  await contract.assertion(navigationAssertion, async () => {
    expect(requests.at(-1)).toMatchObject({
      tenant_id: "a",
      metric: "model_ttft",
      start_date: "2026-11-15",
      end_date: "2026-12-14",
    });
  });
  await contract.assertion(scopedAssertion, async () => {
    expect(requests.at(-1)?.model_id).toBe("31");
    await expect(
      panel().getByRole("row", { name: /2026-12-14/ }),
    ).toContainText("—");
    expect(
      requests.every((query) => !query.tenant_id || query.tenant_id === "a"),
    ).toBe(true);
  });
});
