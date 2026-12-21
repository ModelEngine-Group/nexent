// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { expect } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";
import { installTrajectoryFixture } from "../../infra/automation/d4/fixtures/trajectory";

journey("CHAT-TRAJECTORY-DIAGNOSIS-D4-001", async ({ page, contract }) => {
  const reply = {
    conversation_id: 61,
    assistant_message_id: 33,
    reply_revision: 1,
    feedback_revision: 0,
  };
  const execution = {
    conversation_id: 62,
    trajectory_id: "c0000000-0000-4000-8000-000000000002",
  };
  const reference = {
    ...execution,
    node_id: "lookup-2",
    trace_id: "trace",
    span_id: "span-2",
    name: "查询",
  };
  const writes: string[] = [];
  const snapshots: URL[] = [];
  const filters: URL[] = [];
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  const checkbox = (name: string) =>
    page.getByRole("checkbox", { name, exact: true });
  const toggle = async (name: string) => {
    await page.getByRole("combobox", { name: "本次执行状态" }).click();
    await page
      .locator(".ant-select-item-option-content")
      .getByText(name, { exact: true })
      .click();
  };
  await contract.precondition(
    contract.expectedIds("preconditions")[0],
    async () => {
      await installTrajectoryFixture(page, (request, status) =>
        contract.expectMock5xx(request, status),
      );
      await page.route("**/api/**", async (route) => {
        const request = route.request();
        const url = new URL(request.url());
        const path = url.pathname;
        const ok = (data: unknown) => route.fulfill({ json: { data } });
        if (path.endsWith("/trajectory/records") && url.searchParams.get("facet") === "conversations") {
          return ok({items: [
            { id: "61", name: "月报核对", tenant_id: "tenant" },
            { id: "62", name: "月报明细", tenant_id: "tenant" },
          ], next_cursor: null});
        }
        if (path.endsWith("/user/current_user_info"))
          return ok({
            user: {
              user_id: "administrator",
              tenant_id: "tenant",
              user_email: "fixture@example.test",
              user_role: "OPS",
              roles: ["OPS", "DEV"],
              permissions: [],
              group_ids: [],
              accessiblePages: ["/", "/evaluation", "/observability"],
            },
          });
        if (
          [
            "/api/agent-evaluations",
            "/api/agent/published_list",
            "/api/evaluators",
            "/api/evaluation-sets",
            "/api/model/list",
          ].includes(path)
        )
          return ok([]);
        if (
          request.method() !== "GET" &&
          /attribution|evaluation|evolution/.test(path)
        )
          writes.push(path);
        if (
          path.endsWith("/trajectory/records") &&
          !url.searchParams.has("facet")
        ) {
          filters.push(url);
          const current = Number(url.searchParams.get("page"));
          const first = current === 1;
          const stats = {
            mean_ms: 10,
            p50_ms: 10,
            p90_ms: 10,
            p99_ms: 10,
            sample_count: 1,
          };
          return ok({
            page: current,
            page_size: 10,
            total: 11,
            matched_reply_count: 1,
            independent_execution_count: 1,
            summary: {
              conversation_count: 11,
              duration: stats,
              conversation_duration: stats,
              ttft: stats,
              coverage: { complete: true },
            },
            items: [
              {
                tenant_id: "tenant",
                user_id: "owner",
                user_name: "Owner",
                conversation_id: first ? "61" : "62",
                root_agent_id: "42",
                root_agent_name: "Agent",
                root_agent_version_no: 7,
                models: [],
                round_count: 2,
                status: "success",
                availability: "available",
                coverage: { complete: true },
                started_at: "2026-11-10T01:00:00Z",
                matched_replies: first
                  ? [
                      {
                        source: reply,
                        agent_version_no: 7,
                        question_preview: "核对原问题",
                        answer_preview: "回答",
                        execution_count: 2,
                      },
                    ]
                  : [],
                independent_executions: first
                  ? []
                  : [
                      {
                        trajectory_id: execution.trajectory_id,
                        turn_no: 3,
                        status: "error",
                        agent_id: "42",
                        agent_version_no: 0,
                      },
                    ],
              },
            ],
          });
        }
        if (path.endsWith("/attribution/analyze")) {
          expect(request.postDataJSON().sources).toEqual([reply, execution]);
          const finding = {
            id: "1.1",
            phenomenon: "请求未完成",
            cause: "上游超时",
            impact: "缺少结果",
            expected: "返回结果",
            alternative: "断网",
            verification: "重试",
            evidence: [reference],
            counterevidence: [],
            missing: [],
          };
          return route.fulfill({
            json: {
              method: "trace_agent",
              counts: { executions: 1, replies: 1 },
              groups: [
                {
                  agent_id: 42,
                  agent_version_no: 7,
                  cause: finding.cause,
                  affected: 1,
                  finding_ids: ["1.1"],
                },
              ],
              items: [reply, execution].map((source, i) => ({
                source,
                status: i ? "findings" : "no_findings",
                segments: [],
                missing: [],
                findings: i ? [finding] : [],
              })),
            },
          });
        }
        if (path.endsWith("/trajectory/conversations/62/snapshot")) {
          snapshots.push(url);
          const body = {
            text: "",
            complete: true,
            availability: "available",
            content_id: null,
          };
          const node = {
            id: "lookup-2",
            parent_id: "root",
            name: "查询",
            kind: "tool",
            status: "failed",
            display_trace_id: "lookup-2",
            source: { trace_id: "trace", span_id: "span-2" },
            attributes: {},
            input: body,
            output: { ...body, text: "取回的原始结果" },
            reasoning: { ...body, availability: "not_returned" },
            direct_child_count: 0,
          };
          return ok({
            conversation_id: "62",
            trajectory_id: execution.trajectory_id,
            root_node_id: "root",
            snapshot_id: "snap",
            next_cursor: null,
            nodes: [
              {
                ...node,
                id: "lookup-1",
                source: { trace_id: "trace", span_id: "span-1" },
                output: { ...body, text: "错误的同名步骤" },
              },
              node,
            ],
            context_nodes: [
              {
                ...node,
                id: "root",
                parent_id: null,
                name: "母节点",
                kind: "agent",
                direct_child_count: 2,
                output: body,
              },
            ],
            coverage: { complete: true },
            scope: { kind: "execution", complete: true },
          });
        }
        return route.fallback();
      });
      contract.deferCleanup(async () => {
        await page.unrouteAll({ behavior: "wait" });
        await page.context().clearCookies();
      });
    },
  );
  await contract.step(contract.expectedIds("steps")[0], async () => {
    await page.setViewportSize({width: 1440, height: 980});
    await page.goto("/zh/observability");
    await expect(button("展开记录")).toBeVisible();
    await expect(page.getByText(/命中.*条回复/)).toHaveCount(0);
    await expect(button("诊断归因")).toBeDisabled();
    await expect(button("转为评测用例")).toBeDisabled();
    const bar = page.locator(".trajectory-filters");
    const search = bar.getByRole("combobox", {name: "搜索会话名称或 ID"});
    const latest = () => filters.at(-1)?.searchParams;
    await expect(bar.getByRole("combobox")).toHaveCount(3);
    await expect(button("清除筛选")).toHaveCount(0);
    const tops = await bar.locator(".trajectory-filter-main > *").evaluateAll((els) =>
      els.map((el) => Math.round(el.getBoundingClientRect().top)));
    expect(Math.max(...tops) - Math.min(...tops)).toBeLessThan(4);
    await page.setViewportSize({width: 390, height: 844});
    await expect(search).toBeVisible();
    expect(await bar.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
    await page.setViewportSize({width: 1440, height: 980});
    await search.fill("月报");
    await expect(page.getByText("ID 61", {exact:true})).toBeVisible();
    await page.getByText("ID 62", {exact:true}).hover();
    await search.press("Enter");
    await expect.poll(() => latest()?.get("conversation_query")).toBe("月报");
    expect(latest()?.has("conversation_id")).toBe(false);
    await bar.locator(".ant-input-clear-icon").click();
    await expect(search).toHaveValue("");
    await expect.poll(() => latest()?.has("conversation_query")).toBe(false);
    await search.fill("61");
    await bar.locator(".trajectory-search-submit").click();
    await expect.poll(() => latest()?.get("conversation_query")).toBe("61");
    await search.click();
    await page.getByText("ID 61", {exact:true}).click();
    await expect.poll(() => latest()?.get("conversation_id")).toBe("61");
    expect(latest()?.has("conversation_query")).toBe(false);
    await button("清除筛选").click();
    await expect(search).toHaveValue("");
    await expect.poll(() => latest()?.has("conversation_id")).toBe(false);
    await button("更多筛选").click();
    await toggle("失败");
    await expect(button("匹配 1 条")).toBeVisible();
    expect(filters.at(-1)?.searchParams.get("reply_status")).toBe("error");
    await button("匹配 1 条").click();
    await checkbox("核对原问题").check();
    await page.locator(".ant-pagination-item-2").click();
    await button("展开记录").click();
    await checkbox("独立执行 3").check();
    const count = filters.length;
    await page.getByRole("button", {name: /收起筛选/}).click();
    await expect(bar.getByRole("combobox")).toHaveCount(3);
    await expect(bar.locator(".ant-tag")).toContainText("失败");
    expect(filters).toHaveLength(count);
    await expect(page.getByText(/已选 2 条/)).toBeVisible();
    await expect(button("转为评测用例")).toBeDisabled();
  });
  await contract.step(contract.expectedIds("steps")[1], async () => {
    await button("诊断归因").click();
    await expect(button("开始分析")).toBeEnabled();
    expect(writes).toEqual([]);
    expect(page.url()).not.toContain(execution.trajectory_id);
    expect(page.url()).not.toContain(encodeURIComponent("核对原问题"));
    await button("开始分析").click();
    await page.getByText("上游超时").first().click();
    await checkbox("请求未完成").check();
    await page.getByRole("button", { name: /查询.*lookup-2/ }).click();
    await expect(page.getByRole("dialog")).toContainText("取回的原始结果");
    await expect(page.getByRole("dialog")).not.toContainText("错误的同名步骤");
    expect(
      snapshots.map((s) => [
        s.searchParams.get("trajectory_id"),
        s.searchParams.get("node_id"),
      ]),
    ).toEqual([[execution.trajectory_id, "lookup-2"]]);
    await button("返回诊断报告").click();
    await expect(checkbox("请求未完成")).toBeChecked();
    await button("返回可观测中心").click();
  });
  await contract.assertion(contract.expectedIds("assertions")[0], async () => {
    await expect(checkbox("独立执行 3")).toBeChecked();
    await expect(page.getByText(/已选 2 条/)).toBeVisible();
    expect(filters.at(-1)?.searchParams.get("page")).toBe("2");
    await page.getByRole("button", {name: /更多筛选/}).click();
    await toggle("成功");
    await expect(button("诊断归因")).toBeDisabled();
    await expect.poll(() => filters.at(-1)?.searchParams.get("page")).toBe("1");
  });
  await contract.assertion(contract.expectedIds("assertions")[1], async () => {
    expect(writes).toEqual(["/api/attribution/analyze"]);
  });
});
