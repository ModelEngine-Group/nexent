// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect } from "playwright/test";
import { installTrajectoryFixture } from "../../infra/automation/d4/fixtures/trajectory";
import { journey } from "../../infra/automation/d4/runner/journey";
import { executeFixedScenario } from "../../infra/automation/d4/runner/scenario";

journey("CHAT-TRAJECTORY-SEARCH-D4-001", async (context) => {
  const { page, contract } = context;
  const target = { agent_id: "42", agent_version_no: 7, tool_name: "lookup" };
  const reply = { conversation_id: 62, assistant_message_id: 33, reply_revision: 1, feedback_revision: 0 };
  const execution = { conversation_id: 62, trajectory_id: "c0000000-0000-4000-8000-000000000002" };
  const started_at = "2026-11-10T01:00:00Z";
  const evidence = { ...execution, node_id: "lookup-2", trace_id: "trace", span_id: "span-2", name: "lookup" };
  const writes: string[] = [];
  const searches: Record<string, unknown>[] = [];
  const snapshots: string[][] = [];
  const analyses: Record<string, unknown>[] = [];
  let unavailable = false;
  let showIndependent = true;
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  const check = (turn: number) => page.getByRole("checkbox", { name: `会话 62 · 第 ${turn} 轮` });
  const body = { text: "", complete: true, availability: "available", content_id: null };
  function node(id: string, span: string, text: string) {
    return {
      id, parent_id: "root", name: "lookup", kind: "tool", status: "completed", display_trace_id: id,
      source: { trace_id: "trace", span_id: span }, attributes: {}, input: body, output: { ...body, text },
      reasoning: { ...body, availability: "not_returned" }, direct_child_count: 0, started_at,
      search_target: target,
    };
  }
  const first = node("lookup-1", "span-1", "同名工具的其他结果");
  const second = node("lookup-2", "span-2", "已返回新版报销条款");
  const root = {
    ...first, id: "root", parent_id: null, name: "Friday", kind: "agent", direct_child_count: 2,
    source: { trace_id: "trace", span_id: "root" }, output: body, search_target: undefined,
  };
  function hit(turn: number, numbers: number[]) {
    const trajectory_id = turn === 2 ? execution.trajectory_id : "c0000000-0000-4000-8000-000000000003";
    return {
      conversation_id: 62, trajectory_id, turn_no: turn, agent_id: "12", agent_version_no: 3,
      status: "success", capture_status: "ready", execution_status: "completed", started_at, last_hit: started_at,
      opinion_flag: "N", reply_source: reply, reply_execution_count: 2,
      steps: numbers.map((n) => ({
        ...target, trajectory_id, node_id: "lookup-" + n, trace_id: "trace", span_id: "span-" + n,
        step_order: n, started_at, dispatched: true, step_status: "completed", node_kind: "tool",
        evidence_complete: true, same_target: n === 2, parameters_changed: false, result_changed: false,
      })),
    };
  }

  const open = async () => {
    await page.locator(".trajectory-table-panel").getByRole("button", { name: "Friday", exact: true }).click();
    await page.getByRole("treeitem", { name: /lookup/ }).first().click();
    await expect(button("查找同类操作")).toBeVisible();
    await button("查找同类操作").click();
  };
  await executeFixedScenario(context, {
    preconditions: [async () => {
      await installTrajectoryFixture(page, (req, status) => contract.expectMock5xx(req, status));
      contract.deferCleanup(async () => {
        await page.unrouteAll({ behavior: "wait" });
        await page.context().clearCookies();
      });
      await page.route("**/api/**", async (route) => {
        const request = route.request();
        const url = new URL(request.url());
        const path = url.pathname;
        const ok = (data: unknown) => route.fulfill({ json: { code: 0, data } });
        if (path.endsWith("/user/current_user_info"))
          return ok({ user: {
            user_id: "administrator", tenant_id: "tenant", user_email: "fixture@example.test", user_role: "OPS",
            roles: ["OPS", "DEV"], permissions: [], group_ids: [], accessiblePages: ["/", "/evaluation", "/observability", "/evolution"],
          } });
        if (path.endsWith("/trajectory/steps/search")) {
          expect(request.method()).toBe("POST");
          expect(url.search).toBe("");
          const params = request.postDataJSON();
          searches.push(params);
          if (unavailable) {
            contract.expectMock5xx(request, 503);
            return route.fulfill({ status: 503, json: { detail: { code: "query_unavailable" } } });
          }
          if (showIndependent) {
            const single = hit(1, [1]);
            const id = "c0000000-0000-4000-8000-000000000001";
            return ok({
              execution_count: 3, step_count: 3, dispatch_count: 3, reply_count: 1, unlinked_execution_count: 1,
              items: [hit(2, [1]), hit(3, [1]), {
                ...single, trajectory_id: id, conversation_id: 73, reply_source: null,
                opinion_flag: null, reply_execution_count: 0,
                steps: single.steps.map((step) => ({ ...step, trajectory_id: id })),
              }],
              coverage: "partial", snapshot_id: "revision-0", next_cursor: null,
            });
          }
          return ok({
            execution_count: 2, step_count: 3, dispatch_count: 3, reply_count: 1, unlinked_execution_count: 0,
            items: params.cursor ? [hit(3, [1])] : [hit(2, [1, 2])],
            coverage: "partial", snapshot_id: "revision-1", next_cursor: params.cursor ? null : "page-2",
          });
        }
        if (request.method() !== "GET" && /feedback|opinion|attribution|evaluation|evolution|trajectory/.test(path))
          writes.push(path);
        if (path.endsWith("/snapshot")) {
          const initial = !url.searchParams.has("node_id");
          const id = url.searchParams.get("trajectory_id")!;
          const conversation = path.split("/").at(-2)!;
          if (!initial) snapshots.push([conversation, id, url.searchParams.get("node_id")!]);
          return ok({
            conversation_id: conversation, trajectory_id: id, root_node_id: "root", snapshot_id: "snap",
            nodes: initial ? [root, first, second] : [first, second], context_nodes: initial ? [] : [root],
            next_cursor: null, coverage: { complete: true }, scope: { kind: "execution", complete: true },
          });
        }
        if (path.endsWith("/attribution/history"))
          return route.fulfill({ json: { total: 0, items: [] } });
        if (path.endsWith("/attribution/analyze")) {
          analyses.push(request.postDataJSON());
          const finding = {
            id: "1.1", agent_id: 42, agent_version_no: 7, phenomenon: "金额不符合新版制度",
            cause: "上下文可能缺少新版条款", impact: "金额有误", expected: "按最新标准作答",
            alternative: "选用了旧版本", verification: "核对实际模型输入", evidence: [evidence],
            counterevidence: [], missing: ["缺少实际模型输入，无法确认模型是否看过新版条款"],
          };
          return route.fulfill({ json: {
            history_id: 1, title: "制度核验", method: "trace_agent", counts: { executions: 1, replies: 0 },
            groups: [{ agent_id: 42, agent_version_no: 7, cause: finding.cause, affected: 1, finding_ids: ["1.1"] }],
            items: [{ source: execution, status: "findings", segments: [], missing: [], findings: [finding] }],
          } });
        }
        if (["/api/agent-evaluations", "/api/agent/published_list", "/api/evaluators", "/api/evaluation-sets", "/api/model/list"].includes(path))
          return ok([]);
        return route.fallback();
      });
      await page.setViewportSize({ width: 1440, height: 980 });
      await page.goto("/zh/observability");
    }],
    steps: [
      async () => {
        await open();
        await expect(check(2)).toBeVisible();
        expect(searches[0]).toMatchObject({ ...target, behavior: "all" });
        await expect(page.getByText(/部分运行尚未建好索引/)).toBeVisible();
        const counts = page.getByText(/3 次运行 · 3 个步骤.*实际调用 3 次.*1 条回复.*1 次运行未关联回复/);
        await expect(counts).toBeVisible();
        await check(2).check();
        await check(3).check();
        await page.getByRole("checkbox", { name: "会话 73 · 第 1 轮" }).check();
        await expect(page.getByText(/将提交 1 条完整回复和 1 次单独运行/)).toBeVisible();
        await button("核验结果 · 未知").first().click();
        await page.getByRole("radio", { name: "未通过" }).check();
        await expect(button("保存本次核验")).toBeDisabled();
        await page.getByLabel("填写核验依据").fill("仅本次调查的人工依据");
        await button("保存本次核验").click();
        await expect(page.getByText("已核验 1 条回复，1 条未通过")).toBeVisible();
        await expect(counts).toBeVisible();
        await expect(page.getByText("用户差评", { exact: true })).toHaveCount(2);
        await expect(button("核验结果 · 未通过")).toHaveCount(2);
        await button("结束调查").click();
        expect(writes).toEqual([]);
      },
      async () => {
        showIndependent = false;
        await button("查找同类操作").click();
        await expect(page.getByText(/2 次运行 · 3 个步骤.*实际调用 3 次.*1 条回复/)).toBeVisible();
        await expect(page.getByText("无变化的重复调用", { exact: true })).toBeVisible();
        await expect(check(2)).not.toBeChecked();
        await expect(button("核验结果 · 未知")).toBeVisible();
        await button("查看步骤 3").click();
        const detail = page.getByRole("dialog").filter({ has: button("返回检索结果") }).last();
        await expect(detail).toContainText("已返回新版报销条款");
        await expect(detail).not.toContainText("同名工具的其他结果");
        await button("返回检索结果").click();
        await expect(check(2)).toBeEnabled();
        await check(2).check();
        await page.getByRole("dialog", { name: "历史操作检索" }).getByRole("button", { name: "下一页" }).click();
        await check(3).check();
        await expect(page.getByText(/将提交 1 条完整回复和 0 次单独运行/)).toBeVisible();
        await check(3).uncheck();
        await expect(page.getByText(/将提交 0 条完整回复和 1 次单独运行/)).toBeVisible();
        await button("确认来源并前往诊断").click();
        await expect(button("开始分析")).toBeEnabled();
        expect(writes).toEqual([]);
        expect(page.url()).not.toContain(execution.trajectory_id);
        await button("开始分析").click();
        await page.locator("summary").filter({ hasText: "查看依据" }).click();
        await expect(page.getByText(/缺少实际模型输入，无法确认/).first()).toBeVisible();
        await page.getByRole("button", { name: /查看原始记录.*lookup/ }).click();
        await expect(page.getByRole("dialog")).toContainText("已返回新版报销条款");
        await button("返回诊断报告").click();
        await button("返回可观测中心").click();
      },
      async () => {
        unavailable = true;
        await open();
        await expect(button("重试")).toBeVisible();
        await button("结束调查").click();
        await expect(button("查找同类操作")).toBeVisible();
        await expect(page.getByRole("treeitem", { name: /Friday/ })).toBeVisible();
      },
    ],
    assertions: [
      async () => {
        expect(searches.every((params) => params.agent_id === "42" && params.agent_version_no === 7)).toBe(true);
        expect(JSON.stringify(searches)).not.toContain("人工依据");
        expect(searches.some((params) => params.cursor === "page-2")).toBe(true);
      },
      async () => {
        expect(analyses).toHaveLength(1);
        expect(analyses[0].sources).toEqual([execution]);
        expect(JSON.stringify(analyses)).not.toContain("人工依据");
        expect(snapshots).toEqual(Array(2).fill(["62", execution.trajectory_id, "lookup-2"]));
        expect(searches.at(-2)?.snapshot_id).toBe("revision-1");
      },
      async () => {
        expect(writes).toEqual(["/api/attribution/analyze"]);
        expect(page.url()).not.toContain("lookup");
      },
    ],
  });
});
