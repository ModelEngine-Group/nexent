// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { expect } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";

journey("OPS-CONTEXT-COMPACTION-D4-001", async ({ page, contract }) => {
  const baseURL = process.env.NEXENT_BASE_URL ?? "http://127.0.0.1:3000";
  const fixedTime = new Date("2026-12-15T12:00:00Z");
  const user = {
    user_id: "compaction-operator",
    tenant_id: "a",
    user_email: "ops@nexent.test",
    user_role: "SU",
    roles: ["SU"],
    group_ids: [],
    permissions: ["ops.dashboard:read", "resource.inventory:read"],
    accessiblePages: ["ops-dashboard"],
  };
  await page.clock.setFixedTime(fixedTime);
  await page.setViewportSize({ width: 1600, height: 960 });
  await page.context().addCookies([
    {
      url: baseURL,
      name: "nexent_token_expires_at",
      value: String(Math.max(Date.now(), fixedTime.getTime()) / 1000 + 3600),
    },
  ]);
  await page.addInitScript(() =>
    localStorage.setItem(
      "user_info",
      JSON.stringify({ id: "compaction-operator", tenantId: "a", role: "SU" }),
    ),
  );

  const empty = {
    known_turn_count: 0,
    compressed_turn_count: null,
    applied_count: null,
    compressed_turn_rate: null,
    token_savings_amount: null,
    token_savings_rate: null,
    savings_sample_count: 0,
    sample_dates: [],
  };
  const requests: Record<string, string>[] = [];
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
          total_pages: 1,
        };
        break;
      case "/api/ops/resources":
        json = {
          data: {
            items: [
              { tenant_id: "a", kind: "agent", id: 22, name: "测试 Agent" },
            ],
            total: 1,
          },
        };
        break;
      case "/api/groups/list":
        json = { data: [], total: 0 };
        break;
      case "/api/ops/v1/monitoring/mcp-tools/overview":
        json = { data: { calls_trend: [] } };
        break;
      case "/api/ops/v1/monitoring/skills/summary":
        json = { data: { current_skill_count: 0 } };
        break;
      case "/api/ops/v1/monitoring/agents/summary":
        json = {
          tokens: { total_tokens: null },
          data: {
            execution_count: 0,
            succeeded_count: 0,
            failed_count: 0,
            success_rate: null,
          },
        };
        break;
      case "/api/ops/v1/monitoring/agents":
        json = { data: { items: [], total: 0, current_agent_count: 1 } };
        break;
      case "/api/ops/v1/monitoring/latency-percentiles":
        json = {
          data: {
            summary: {
              sample_count: 0,
              p50_ms: null,
              p95_ms: null,
              p99_ms: null,
            },
            days: [],
          },
        };
        break;
      case "/api/ops/v1/monitoring/compaction/summary": {
        expect(route.request().method()).toBe("GET");
        requests.push(Object.fromEntries(searchParams));
        const covered =
          searchParams.get("start_date") === "2026-11-16" && tenant === "a";
        const selected = searchParams.get("agent_id") === "22";
        const data = !covered
          ? empty
          : selected
            ? {
                ...empty,
                known_turn_count: 1,
                compressed_turn_count: 0,
                applied_count: 0,
                compressed_turn_rate: 0,
                sample_dates: ["2026-12-05"],
              }
            : {
                ...empty,
                known_turn_count: 4,
                compressed_turn_count: 3,
                applied_count: 4,
                compressed_turn_rate: 0.75,
                token_savings_amount: "140",
                token_savings_rate: 0.14,
                savings_sample_count: 2,
                sample_dates: ["2026-12-01", "2026-12-05"],
              };
        json = {
          coverage_state: covered ? "partial" : "uncovered",
          data_as_of: null,
          is_stale: false,
          data,
        };
        break;
      }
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
    page.getByRole("region", { name: "上下文压缩（按问答轮次）" });
  const card = (label: string) =>
    panel()
      .locator("dl > div")
      .filter({
        has: page.getByText(label, { exact: true }),
      });
  const compressed = card("已压缩轮次占比");
  const applied = card("已应用压缩次数");
  const amount = card("Token 节省量");
  const savings = card("Token 节省率（估算）");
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
  await contract.step(contract.expectedIds("steps")[0], async () => {
    await choose("租户", "测试租户");
    await page.getByText("近一个月", { exact: true }).click();
    await expect(compressed.locator("dd")).toHaveText("75%");
    await expect(
      compressed.getByText("3 / 4 轮", { exact: true }),
    ).toBeVisible();
    await expect(applied.locator("dd")).toHaveText("4");
    await expect(amount.locator("dd")).toHaveText("140");
    await expect(panel().locator("dt")).toHaveText([
      "已压缩轮次占比",
      "已应用压缩次数",
      "Token 节省量",
      "Token 节省率（估算）",
    ]);
    await expect(savings.locator("dd")).toHaveText("14%");
    await expect(
      savings.getByText("有效轮次 2", { exact: true }),
    ).toBeVisible();
    await expect(panel().getByText(/覆盖不完整/)).toBeVisible();
    await expect(
      panel().getByRole("button", { name: "按 Agent 查看" }),
    ).toHaveCount(0);
    const overviewReads = requests.length;
    await page.getByRole("tab", { name: "智能体", exact: true }).click();
    await expect(panel()).toHaveCount(0);
    expect(requests).toHaveLength(overviewReads);
    await choose("智能体", "测试 Agent");
    await expect(panel()).toBeVisible();
    await expect
      .poll(() => requests.at(-1))
      .toMatchObject({ tenant_id: "a", agent_id: "22" });
    await expect(compressed.locator("dd")).toHaveText("0%");
    await expect(applied.locator("dd")).toHaveText("0");
    await expect(amount.locator("dd")).toHaveText("—");
    await expect(savings.locator("dd")).toHaveText("—");
    await expect(
      savings.getByText("有效轮次 0", { exact: true }),
    ).toBeVisible();
    await page.getByText("近七天", { exact: true }).click();
  });
  await contract.assertion(contract.expectedIds("assertions")[0], async () => {
    await expect(panel().getByText("所选范围暂无可统计的轮次")).toBeVisible();
    await expect(compressed.locator("dd")).toHaveText("—");
    await expect(applied.locator("dd")).toHaveText("—");
    await expect(amount.locator("dd")).toHaveText("—");
    await expect(savings.locator("dd")).toHaveText("—");
    expect(requests.at(-1)).toMatchObject({
      tenant_id: "a",
      agent_id: "22",
      start_date: "2026-12-09",
      end_date: "2026-12-15",
    });
    expect(
      requests.every(
        (request) =>
          (!request.agent_id || request.agent_id === "22") &&
          !request.resource_group,
      ),
    ).toBe(true);
    expect(
      requests.every(
        (request) => !request.tenant_id || request.tenant_id === "a",
      ),
    ).toBe(true);
  });
});
