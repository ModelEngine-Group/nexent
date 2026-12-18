// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { expect } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";

journey("OPS-TOKEN-ATTRIBUTION-D4-001", async ({ page, contract }) => {
  const baseURL = process.env.NEXENT_BASE_URL ?? "http://127.0.0.1:3000";
  const fixedTime = new Date("2026-12-15T12:00:00Z");
  const user = {
    user_id: "token-operator",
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
      JSON.stringify({ id: "token-operator", tenantId: "a", role: "SU" }),
    ),
  );

  const summaryRequests: string[] = [];
  const metricRequests: Record<string, string>[] = [];
  const namedRequests: Record<string, string>[] = [];
  const detailRequests: Record<string, string>[] = [];
  let fail = false;
  const total = {
    input_tokens: "100",
    output_tokens: "25",
    total_tokens: "125",
    request_count: 2,
    eligible_request_count: 2,
    reported_request_count: 1,
    reporting_coverage: 0.5,
  };
  await page.route("**/api/**", async (route) => {
    const req = route.request();
    const { pathname, searchParams } = new URL(req.url());
    const tenant = searchParams.get("tenant_id");
    if (
      pathname.endsWith("/latency-percentiles") ||
      pathname.endsWith("/compaction/summary")
    ) {
      metricRequests.push(Object.fromEntries(searchParams));
    }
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
          data: [
            { tenant_id: "a", tenant_name: "测试租户" },
            { tenant_id: "b", tenant_name: "另一租户" },
          ],
          total: 2,
          total_pages: 1,
        };
        break;
      case "/api/groups/list":
        json = { data: [{ group_id: 7, group_name: "平台组" }] };
        break;
      case "/api/ops/v1/monitoring/token-usage/users": {
        namedRequests.push(Object.fromEntries(searchParams));
        if (fail) {
          contract.expectMock5xx(req, 503);
          await route.fulfill({
            status: 503,
            json: { detail: "Fixture unavailable" },
          });
          return;
        }
        const search = searchParams.get("search");
        const page = Number(searchParams.get("page"));
        const items =
          tenant === "b"
            ? []
            : search === "周安"
              ? [{ ...total, user_id: "zhou", username: "周安" }]
              : page === 1
                ? [
                    {
                      ...total,
                      user_id: "li",
                      username: "李敏" + "测试超长用户名".repeat(12),
                    },
                  ]
                : [{ ...total, user_id: "zhou", username: "周安" }];
        json = { data: { items, total: tenant === "b" ? 0 : search ? 1 : 21 } };
        break;
      }
      case "/api/ops/v1/monitoring/token-usage/users/zhou": {
        detailRequests.push(Object.fromEntries(searchParams));
        const tokens =
          searchParams.get("start_date") === "2026-11-16" ? "300" : "125";
        json = {
          data: {
            user_id: "zhou",
            username: "周安",
            total: { ...total, total_tokens: tokens },
            daily: [
              { ...total, total_tokens: tokens, statistic_date: "2026-12-15" },
            ],
          },
        };
        break;
      }
      case "/api/ops/resources":
        json = { data: { items: [], total: 0 } };
        break;
      case "/api/ops/v1/monitoring/mcp-tools/overview":
        json = { data: { calls_trend: [] } };
        break;
      case "/api/ops/v1/monitoring/skills/summary":
        json = { data: { current_skill_count: 0 } };
        break;
      case "/api/ops/v1/monitoring/agents/summary":
        json = {
          data: {},
          tokens: { total_tokens: null },
          token_status: { coverage_state: "uncovered" },
        };
        break;
      case "/api/ops/v1/monitoring/agents":
        json = { data: { items: [], total: 0 } };
        break;
      case "/api/ops/v1/monitoring/compaction/summary":
        json = {
          data: {
            known_turn_count: 0,
            compressed_turn_count: null,
            compressed_turn_rate: null,
            applied_count: null,
            token_savings_rate: null,
            savings_sample_count: 0,
            sample_dates: [],
          },
        };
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
      case "/api/ops/v1/monitoring/token-usage/summary":
        summaryRequests.push(pathname);
        break;
    }
    await route.fulfill({ json });
  });
  const panel = () => page.getByRole("region", { name: "用户 Token 用量" });
  const userGroup = () =>
    panel()
      .locator(".ant-select")
      .filter({
        has: page.getByRole("combobox", { name: "用户组", exact: true }),
      });
  const userSearch = () => panel().getByRole("searchbox", { name: "搜索用户名" });
  const searchButton = () => panel().locator(".ant-input-search-btn");
  const latency = page.getByRole("region", { name: "耗时分位数" });
  const compaction = page.getByRole("region", {
    name: "上下文压缩（按问答轮次）",
  });
  const panelGap = async (
    upper: ReturnType<typeof panel>,
    lower: ReturnType<typeof panel>,
  ) => {
    const topBox = await upper.boundingBox();
    const bottomBox = await lower.boundingBox();
    return topBox && bottomBox ? bottomBox.y - topBox.y - topBox.height : 0;
  };
  const select = async (label: string, value: string) => {
    await page.getByRole("combobox", { name: label, exact: true }).click();
    await page
      .locator(".ant-select-dropdown:visible .ant-select-item-option")
      .getByText(value, { exact: true })
      .click();
  };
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
    await expect(panel()).toHaveCount(1);
    await expect(
      page.getByRole("heading", { name: "全量用户用量" }),
    ).toHaveCount(0);
    await expect(
      panel().getByText("请选择租户查看用户 Token 用量。"),
    ).toBeVisible();
    await expect(panel().getByRole("textbox")).toHaveCount(0);
    expect(namedRequests).toHaveLength(0);
    await expect.poll(() => panelGap(latency, compaction)).toBeGreaterThan(0);
    await expect.poll(() => panelGap(compaction, panel())).toBeGreaterThan(0);
    await select("租户", "测试租户");
    const searchField = panel().locator(
      ".ant-input-search > .ant-input-affix-wrapper",
    );
    await expect
      .poll(async () => {
        const boxes = await Promise.all([
          searchField.boundingBox(),
          searchButton().boundingBox(),
          userGroup().boundingBox(),
        ]);
        return boxes.map((box) => box && Math.round(box.height));
      })
      .toEqual([32, 32, 32]);
    const userRow = panel().getByRole("row", { name: /李敏/ });
    await expect(userRow).toContainText("部分请求未上报");
    await expect(userRow.getByRole("cell", { name: "125", exact: true })).toHaveCSS(
      "text-align",
      "right",
    );
    await expect(userRow.getByRole("cell", { name: "2", exact: true })).toHaveCSS(
      "text-align",
      "right",
    );
    await expect(
      panel().getByRole("columnheader", { name: "Token 上报覆盖率" }),
    ).toHaveCount(0);
    await expect(panel().locator("table")).toHaveCSS("table-layout", "fixed");
    const name = userRow
      .getByRole("button", { name: /李敏/ })
      .getByText(/李敏/);
    await expect(name).toHaveCSS("text-overflow", "ellipsis");
    const viewport = page.viewportSize()!;
    await page.setViewportSize({ ...viewport, width: 2400 });
    const widths = await panel()
      .getByRole("columnheader")
      .evaluateAll((headers) =>
        headers.map((header) => header.getBoundingClientRect().width),
      );
    const tableWidth = widths.reduce((sum, width) => sum + width, 0);
    expect(widths[0]).toBeLessThan(tableWidth / 2);
    await page.setViewportSize(viewport);
    await expect
      .poll(() =>
        name.evaluate((label) => label.scrollWidth > label.clientWidth),
      )
      .toBe(true);
    fail = true;
    await page.getByText("近一个月", { exact: true }).click();
    await expect(panel().getByRole("alert")).toBeVisible();
    await expect(latency).toBeVisible();
    fail = false;
    await panel().getByRole("button", { name: "刷新", exact: true }).click();
  });
  await contract.assertion(contract.expectedIds("assertions")[0], async () => {
    await expect(panel().getByRole("row", { name: /李敏/ })).toContainText(
      "125",
    );
    expect(namedRequests.at(-1)).toMatchObject({
      tenant_id: "a",
      start_date: "2026-11-16",
      end_date: "2026-12-15",
    });
    await panel().locator(".ant-pagination-item-2").click();
    await expect(panel().getByRole("button", { name: "周安" })).toBeVisible();
    expect(namedRequests.at(-1)).toMatchObject({ tenant_id: "a", page: "2" });
    await select("用户组", "平台组");
    await page.getByRole("tab", { name: "智能体", exact: true }).click();
    const resourceGroup = page
      .locator(".ant-select")
      .filter({
        has: page.getByRole("combobox", { name: "用户组", exact: true }),
      });
    await expect(resourceGroup).toContainText("全部用户组");
    await select("用户组", "无用户组");
    await page.getByRole("tab", { name: "概览", exact: true }).click();
    await expect(userGroup()).toContainText("平台组");

    const search = userSearch();
    await search.fill("李敏");
    await searchButton().click();
    await expect
      .poll(() => namedRequests.at(-1))
      .toMatchObject({ page: "1", resource_group: "7", search: "李敏" });
    await search.fill("周安");
    await search.press("Enter");
    await expect(panel().getByRole("button", { name: "周安" })).toBeVisible();
    expect(namedRequests.at(-1)).toMatchObject({
      tenant_id: "a",
      page: "1",
      resource_group: "7",
      search: "周安",
    });
    await panel().getByRole("button", { name: "周安" }).click();
    const drawer = page.getByRole("dialog", { name: "周安" });
    await expect(
      drawer.getByText("1 / 2 次（50%）", { exact: true }).first(),
    ).toBeVisible();
    await expect(
      drawer.getByText("300", { exact: true }).first(),
    ).toBeVisible();
    await page.getByText("近七天", { exact: true }).click();
    await expect(
      drawer.getByText("125", { exact: true }).first(),
    ).toBeVisible();
    expect(detailRequests.at(-1)).toMatchObject({
      tenant_id: "a",
      resource_group: "7",
      start_date: "2026-12-09",
    });
    await select("租户", "另一租户");
    await expect(drawer).toHaveCount(0);
    await expect(panel().getByRole("button", { name: "周安" })).toHaveCount(0);
    expect(detailRequests.every((query) => query.tenant_id === "a")).toBe(true);
    await expect
      .poll(() => namedRequests.at(-1))
      .toMatchObject({ tenant_id: "b", page: "1" });
    expect(namedRequests.at(-1)).not.toHaveProperty("resource_group");
    await expect(panel()).toHaveCount(1);
    expect(metricRequests.length).toBeGreaterThan(0);
    for (const query of metricRequests)
      expect(query).not.toHaveProperty("user_id");
    for (const query of metricRequests.filter(
      (query) => query.agent_id == null,
    )) {
      // Overview requests are tenant/date scoped; the resource page can have its own group.
      if (query.resource_group) expect(query.resource_group).toBe("ungrouped");
    }
    expect(summaryRequests).toHaveLength(0);
  });
});
