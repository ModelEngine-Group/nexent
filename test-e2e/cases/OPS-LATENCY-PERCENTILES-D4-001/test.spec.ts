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
  const listRequests: Record<string, string>[] = [];
  const modelSource = "OpenAI-API-Compatible-End-Point";
  const longSkillName = "测试超长技能名称".repeat(18);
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
              { tenant_id: "a", kind: "agent", id: 22, name: "测试智能体" },
            ],
            total: 2,
          },
        };
        break;
      case "/api/ops/v1/monitoring/mcp-tools/overview":
        json = { data: { calls_trend: [] } };
        break;
      case "/api/ops/v1/monitoring/mcp-tools/catalog":
        json = {
          data: [
            {
              service_id: 42,
              name: "测试服务",
              type: "api_convert",
              tool_names: ["测试工具"],
            },
          ],
        };
        break;
      case "/api/ops/v1/monitoring/skills/summary":
        json = { data: { current_skill_count: 0 } };
        break;
      case "/api/ops/v1/monitoring/skills":
        json = {
          data: {
            items: [
              {
                tenant_id: "a",
                skill_id: "layout-skill",
                skill_name: longSkillName,
                source: "official",
                metrics: { usage_count: 5 },
              },
            ],
            total: 1,
          },
        };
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
        listRequests.push(Object.fromEntries(searchParams));
        json = searchParams.has("latency_metric")
          ? {
              data: {
                items: [
                  {
                    tenant_id: "a",
                    agent_id: 22,
                    name: "测试智能体",
                    latency_percentiles: values,
                  },
                ],
                total: 1,
                current_agent_count: 1,
              },
            }
          : { data: { items: [], total: 0, current_agent_count: 1 } };
        break;
      case "/api/ops/v1/monitoring/models/summary":
        json = {
          data: { request_count: null, total_tokens: null, error_rate: null },
        };
        break;
      case "/api/ops/v1/monitoring/models":
        listRequests.push(Object.fromEntries(searchParams));
        json = searchParams.has("latency_metric")
          ? {
              data: {
                items: [
                  {
                    tenant_id: "a",
                    model_id: 31,
                    model_name: "测试模型",
                    model_factory: modelSource,
                    latency_percentiles: values,
                  },
                  {
                    tenant_id: "a",
                    model_id: 32,
                    model_name: "无耗时样本的模型",
                    metrics: { request_count: 0 },
                    latency_percentiles: empty,
                  },
                ],
                total: 2,
              },
            }
          : { data: { items: [], total: 0 } };
        break;
      case "/api/ops/v1/monitoring/mcp-tools":
        listRequests.push(Object.fromEntries(searchParams));
        json = searchParams.has("latency_metric")
          ? {
              data: {
                items: [
                  {
                    tenant_id: "a",
                    mcp_server_id: 42,
                    mcp_server_name: "测试服务",
                    mcp_server_type: "api_convert",
                    metrics: { request_count: 0 },
                    latency_percentiles: values,
                  },
                ],
                total: 1,
              },
            }
          : { data: { items: [], total: 0 } };
        break;
      case "/api/ops/v1/monitoring/latency-percentiles": {
        expect(route.request().method()).toBe("GET");
        requests.push(Object.fromEntries(searchParams));
        const hasFacts = searchParams.get("start_date") !== "2026-12-08";
        const summary = hasFacts ? values : empty;
        json = {
          data: {
            summary,
            days: [
              {
                statistic_date: searchParams.get("start_date"),
                has_facts: true,
                ...summary,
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

  const detailTable = (heading: string) =>
    page.getByRole("region", { name: heading, exact: true }).locator("table");
  const tableOverflow = (heading: string) =>
    detailTable(heading).evaluate(
      (table) =>
        Math.ceil(table.getBoundingClientRect().width) -
        table.parentElement!.clientWidth,
    );
  const expectLatencyColumnOrder = async (heading: string, labels: string[]) => {
    const latencyHeaders = detailTable(heading)
      .getByRole("columnheader")
      .filter({ hasText: /(?:平均.*耗时|耗时分位数)（ms）/ });
    await expect(latencyHeaders).toHaveText(labels);
  };

  const expectTableFits = async (heading: string) => {
    await expect(detailTable(heading)).toHaveCSS("table-layout", "fixed");
    await expect.poll(() => tableOverflow(heading)).toBeLessThanOrEqual(1);
  };

  const expectMetricsBelowSummary = async (
    summaryLabel: string,
    trendLabel: string,
    hasCompaction = false,
  ) => {
    const metrics = page.getByRole("region", { name: "监控指标", exact: true });
    const summary = metrics.locator(`dl[aria-label="${summaryLabel}"]`);
    const heading = metrics.getByRole("heading", {
      name: "监控指标",
      exact: true,
    });
    const latency = metrics.getByRole("region", {
      name: "耗时分位数",
      exact: true,
    });
    const trend = metrics.getByRole("region", {
      name: trendLabel,
      exact: true,
    });
    const compaction = metrics.getByRole("region", {
      name: "上下文压缩（按问答轮次）",
    });
    await expect(summary).toBeVisible();
    await expect(latency).toBeVisible();
    await expect(trend).toBeVisible();
    await expect
      .poll(async () => {
        const [cards, title, percentile, calls] = await Promise.all([
          summary.boundingBox(),
          heading.boundingBox(),
          latency.boundingBox(),
          trend.boundingBox(),
        ]);
        return Boolean(
          cards &&
          title &&
          percentile &&
          calls &&
          cards.y < title.y &&
          title.y < percentile.y &&
          percentile.y < calls.y,
        );
      })
      .toBe(true);
    await expect(compaction).toHaveCount(hasCompaction ? 1 : 0);
    if (hasCompaction) {
      await expect
        .poll(async () => {
          const [percentile, compression, calls] = await Promise.all([
            latency.boundingBox(),
            compaction.boundingBox(),
            trend.boundingBox(),
          ]);
          return Boolean(
            percentile &&
            compression &&
            calls &&
            compression.y - percentile.y - percentile.height >= 16 &&
            calls.y - compression.y - compression.height >= 16,
          );
        })
        .toBe(true);
    }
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
  const [overview, modelTab, modelScope] = contract.expectedIds("steps");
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
  await contract.step(modelTab, async () => {
    await choose("耗时分位数", "模型首 Token 耗时");
    const expectedScope = {
      tenant_id: "a",
      metric: "model_ttft",
      start_date: "2026-11-15",
      end_date: "2026-12-14",
    };
    await expect.poll(() => requests.at(-1)).toEqual(expectedScope);
    await expect(
      panel().getByRole("button", { name: "查看对应资源监控" }),
    ).toHaveCount(0);
    const overviewReads = requests.length;
    const model = page.getByRole("tab", { name: "模型", exact: true });
    await model.click();
    await expect(model).toHaveAttribute("aria-selected", "true");
    await expect(
      page.getByRole("heading", { name: "全部模型 · 测试租户" }),
    ).toBeVisible();
    await expect(panel()).toHaveCount(0);
    await expect(
      detailTable("模型明细").getByText("P95 20", { exact: true }),
    ).toHaveCount(2);
    await expectLatencyColumnOrder("模型明细", [
      "平均请求耗时（ms）",
      "请求耗时分位数（ms）",
      "平均首 Token 耗时（ms）",
      "首 Token 耗时分位数（ms）",
    ]);
    await expect
      .poll(() =>
        [...listRequests]
          .reverse()
          .find((item) => item.latency_metric === "model_ttft"),
      )
      .toMatchObject({
        latency_metric: "model_ttft",
        tenant_id: "a",
        start_date: "2026-11-15",
      });
    const modelTable = detailTable("模型明细");
    const emptyModel = modelTable.getByRole("row", { name: /无耗时样本的模型/ });
    await expect(emptyModel.getByRole("cell", { name: "0", exact: true })).toHaveCSS(
      "text-align",
      "start",
    );
    const latencyColumnIndex = await modelTable
      .getByRole("columnheader", { name: "请求耗时分位数（ms）", exact: true })
      .evaluate((header: HTMLTableCellElement) => header.cellIndex);
    const emptyLatency = emptyModel.getByRole("cell").nth(latencyColumnIndex);
    await expect(emptyLatency).toHaveText("—");
    await expect(emptyLatency).toHaveCSS("text-align", "start");
    const source = modelTable.getByRole("cell", { name: modelSource, exact: true });
    await expect(source).toHaveCSS("text-align", "start");
    await expect(source).toHaveCSS("text-overflow", "ellipsis");
    await expect(source).toHaveAttribute("title", modelSource);
    const headerWidths = () =>
      modelTable.getByRole("columnheader").evaluateAll((headers) =>
        headers.map((header) => Math.round(header.getBoundingClientRect().width)),
      );
    await page.setViewportSize({ width: 2000, height: 960 });
    const compactWidths = await headerWidths();
    await page.setViewportSize({ width: 2400, height: 960 });
    const wideWidths = await headerWidths();
    expect(wideWidths[0]).toBeGreaterThan(compactWidths[0]);
    expect(wideWidths[latencyColumnIndex]).toBeGreaterThan(
      compactWidths[latencyColumnIndex],
    );
    await page.setViewportSize({ width: 1600, height: 960 });
    const refresh = page.getByRole("button", { name: "刷新", exact: true });
    await refresh.click();
    await expect(refresh).not.toHaveClass(/ant-btn-loading/);
    expect(requests).toHaveLength(overviewReads);
  });
  await contract.step(modelScope, async () => {
    await choose("模型", "测试模型");
    await expect.poll(() => requests.at(-1)).toMatchObject({ model_id: "31" });
    await expect(
      detailTable("模型明细").getByRole("columnheader", {
        name: /^(执行耗时|首答耗时)分位数/,
      }),
    ).toHaveCount(0);
    const trend = panel().getByRole("group", { name: "按日分位数" });
    const chart = trend.getByRole("application");
    await chart.focus();
    await expect(
      trend.getByText("2026-11-15 · 有效样本 2", { exact: true }),
    ).toBeVisible();
    const tooltipValues = trend.locator(".recharts-tooltip-item-value");
    await expect(tooltipValues).toHaveText(["10 毫秒", "20 毫秒", "30 毫秒"]);
    await chart.press("ArrowRight");
    await expect(
      trend.getByText("2026-12-14 · 有效样本 —", { exact: true }),
    ).toBeVisible();
    await expect(tooltipValues).toHaveText(["", "", ""]);
    await expect(panel().getByRole("table")).toHaveCount(0);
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
      model_id: "31",
    });
  });
  await contract.assertion(scopedAssertion, async () => {
    expect(requests.at(-1)?.model_id).toBe("31");
    await page.getByText("近七天", { exact: true }).click();
    await expect(panel().getByRole("status")).toHaveText(
      "所选范围没有有效耗时样本",
    );
    await expect(panel().getByText(/缺失日期以断线表示/)).toHaveCount(0);
    await expect(
      panel().getByRole("group", { name: "按日分位数" }),
    ).toHaveCount(0);
    await expect(panel().locator("details")).toHaveCount(0);
    await expectMetricsBelowSummary("模型指标概览", "调用趋势");
    await page.setViewportSize({ width: 1440, height: 960 });
    await expectTableFits("模型明细");
    await page.setViewportSize({ width: 1024, height: 960 });
    await expect.poll(() => tableOverflow("模型明细")).toBeGreaterThan(0);
    await page.setViewportSize({ width: 1440, height: 960 });
    let reads = requests.length;
    await choose("模型", "全部模型");
    await expect(panel()).toHaveCount(0);
    expect(requests).toHaveLength(reads);

    await page.getByRole("tab", { name: "智能体", exact: true }).click();
    await expect(
      page.getByRole("region", { name: "上下文压缩（按问答轮次）" }),
    ).toHaveCount(0);
    await expect(panel()).toHaveCount(0);
    expect(requests).toHaveLength(reads);
    await expect(
      detailTable("智能体明细").getByText("P50 10", { exact: true }),
    ).toHaveCount(2);
    await expect(
      detailTable("智能体明细").getByText("P50 10", { exact: true }).first(),
    ).toHaveCSS("text-align", "start");
    await expectLatencyColumnOrder("智能体明细", [
      "平均执行耗时（ms）",
      "执行耗时分位数（ms）",
      "平均首答耗时（ms）",
      "首答耗时分位数（ms）",
    ]);
    await expect
      .poll(() =>
        [...listRequests]
          .reverse()
          .find((item) => item.latency_metric === "agent_duration"),
      )
      .toMatchObject({ latency_metric: "agent_duration" });
    await choose("智能体", "测试智能体");
    await expect
      .poll(() => requests.at(-1))
      .toMatchObject({
        tenant_id: "a",
        agent_id: "22",
        metric: "agent_duration",
        start_date: "2026-12-08",
      });
    await expectMetricsBelowSummary("智能体指标概览", "调用趋势", true);
    await expectTableFits("智能体明细");
    reads = requests.length;
    await choose("智能体", "全部智能体");
    await expect(panel()).toHaveCount(0);
    expect(requests).toHaveLength(reads);

    await page.getByRole("tab", { name: "MCP", exact: true }).click();
    await expect(
      page.getByRole("heading", { name: "全部服务 · 测试租户" }),
    ).toBeVisible();
    await expect(panel()).toHaveCount(0);
    expect(requests).toHaveLength(reads);
    await expectLatencyColumnOrder("MCP 服务明细", [
      "平均调用耗时（ms）",
      "调用耗时分位数（ms）",
    ]);
    await expect(
      detailTable("MCP 服务明细").getByText("P99 30", { exact: true }),
    ).toHaveCSS("text-align", "start");
    await expect(
      detailTable("MCP 服务明细").getByRole("cell", { name: "0", exact: true }),
    ).toHaveCSS("text-align", "start");
    await expect
      .poll(() => listRequests.at(-1))
      .toMatchObject({
        dimension: "services",
        latency_metric: "mcp_duration",
      });
    await choose("MCP", "测试服务");
    await expect
      .poll(() => requests.at(-1))
      .toEqual({
        tenant_id: "a",
        server_id: "42",
        metric: "mcp_duration",
        start_date: "2026-12-08",
        end_date: "2026-12-14",
      });
    await expectMetricsBelowSummary("MCP 指标概览", "工具调用趋势");
    await expectTableFits("工具明细");
    await choose("MCP 工具", "测试工具");
    await expect
      .poll(() => requests.at(-1))
      .toMatchObject({
        server_id: "42",
        tool_name: "测试工具",
      });
    reads = requests.length;
    await choose("MCP", "全部服务");
    await expect(panel()).toHaveCount(0);
    expect(requests).toHaveLength(reads);

    await page.getByRole("tab", { name: "Skill", exact: true }).click();
    await expect(
      page.getByRole("region", { name: "Skill 使用趋势", exact: true }),
    ).toBeVisible();
    await expectTableFits("Skill 明细");
    await expect(
      detailTable("Skill 明细").getByRole("cell", { name: "5", exact: true }),
    ).toHaveCSS("text-align", "start");
    const skillName = detailTable("Skill 明细")
      .locator("span")
      .and(page.getByTitle(longSkillName));
    await expect(skillName).toHaveCSS("text-overflow", "ellipsis");
    await expect
      .poll(() =>
        skillName.evaluate((label) => label.scrollWidth > label.clientWidth),
      )
      .toBe(true);
    await expect(panel()).toHaveCount(0);
    await expect(
      page.getByRole("region", { name: "上下文压缩（按问答轮次）" }),
    ).toHaveCount(0);
    expect(
      requests.every((query) => !query.tenant_id || query.tenant_id === "a"),
    ).toBe(true);
  });
});
