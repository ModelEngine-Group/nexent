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
  const feedbackWrites: string[] = [];
  const inputPages: string[][] = [];
  const independentId = (i: number) =>
    execution.trajectory_id.slice(0, -2) + String(i + 2).padStart(2, "0");
  const longReplies = Array.from({ length: 11 }, (_, index) => {
    const turn = index === 10 ? 12 : index + 1;
    const segments = (turn === 10 ? [10, 11] : [turn]).map((n) => ({
      trajectory_id: "f0000000-0000-4000-8000-" + String(n).padStart(12, "0"),
      models: n === 1 ? ["DeepSeek-V3", "Qwen3"] : ["DeepSeek-V3"],
      duration_ms: n === 1 ? 1250 : n === 2 ? 0 : n * 342,
      total_tokens: n === 1 ? 302 : n === 2 ? 0 : n * 135,
      turn_no: n,
      status: n === 10 ? "error" : "success",
      agent_id: "42",
      agent_version_no: 7,
      started_at: new Date(Date.UTC(2026, 10, 10, 1, n)).toISOString(),
    }));
    return {
      source: { ...reply, assistant_message_id: 100 + turn },
      question_preview: ["汇总十一月的销售额", "核对各区域的回款进度", "列出逾期订单", "补充预算完成率", "毛利率有什么变化？", "拆分渠道费用", "统计本月新客户", "比较华东区各城市", "整理部门例会摘要", "核对月报差异", "导出月报摘要"][index],
      answer_preview: ["本月销售额为 328 万元，环比增长 8.6%。", "华东和华南已按期到账。", "两笔尾款尚未到账。", "华东区完成率为 106%。", "整体毛利率提升 0.6 个百分点。", "已按直营、经销和线上渠道分类。", "本月新增客户 21 家。", "杭州增幅为 7.2%。", "已整理销售、回款和风险三项内容。", "差异来自两笔跨月回款。", "月报已整理完成。"][index],
      execution_count: segments.length,
      opinion_flag: turn === 1 || turn === 12 ? "Y" : turn === 10 ? "N" : null,
      has_comment: turn === 1 || turn === 10,
      comment_preview: turn === 1 ? "数据清晰" : turn === 10 ? "请核对明细" : null,
      agent_version_no: 7, root_agent_id: "42", started_at: segments[0].started_at,
      segments,
    };
  });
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
        if (request.method() !== "GET" && /feedback|opinion|trajectory/.test(path)) feedbackWrites.push(path);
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
              accessiblePages: ["/", "/evaluation", "/observability", "/evolution"],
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
          const long = first && !url.searchParams.has("reply_status");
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
            matched_reply_count: long ? longReplies.length : 1,
            independent_execution_count: 11,
            summary: {
              complete: true, scope_type: "tenant", computed_at: "2026-11-10T01:00:00Z",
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
                root_agent_name: "财务助手",
                conversation_title: first ? "十一月月报核对" : "订单回款",
                root_agent_version_no: 7,
                models: ["DeepSeek-V3"],
                duration_ms: 28800,
                usage: {total: 12418, complete: true},
                round_count: long ? 12 : first ? 2 : 13,
                status: "success",
                availability: "available",
                coverage: { complete: true },
                started_at: "2026-11-10T01:00:00Z",
                matched_replies: long ? longReplies : first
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
                  : Array.from({length: 11}, (_, i) => ({
                      trajectory_id: independentId(i),
                      feedback: i === 0 || i === 10
                        ? { opinion_flag: "N", has_comment: true, comment_preview: "请核对到账时间",
                            question_preview: i === 0 ? "订单回款还有哪些未到账？" : "把未到账订单按地区汇总",
                            answer_preview: "尚有两笔回款需要核实。" }
                        : i === 1 ? { opinion_flag: "Y", has_comment: false, question_preview: "列出逾期超过一周的订单", answer_preview: "共两笔。" } : undefined,
                      models: ["Qwen3"],
                      duration_ms: 2350,
                      total_tokens: 120 + i,
                      turn_no: i + 3,
                      status: "error",
                      agent_id: "42",
                      started_at: "2026-11-10T01:00:00Z",
                      agent_version_no: 0,
                    })),
              },
            ],
          });
        }
        if (path.endsWith("/attribution/history")) {
          const items = writes.includes("/api/attribution/analyze")
            ? [{ history_id: 1, title: "月报调查", create_time: "2026-11-10T01:00:00Z",
                 summary: { executions: 1, replies: 1, findings: 1 } }]
            : [];
          return route.fulfill({ json: { total: items.length, items } });
        }
        if (path.endsWith("/attribution/analyze")) {
          expect(request.postDataJSON().sources).toEqual([reply, execution]);
          const finding = {
            id: "1.1",
            agent_id: 42,
            agent_version_no: 7,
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
              history_id: 1,
              title: "月报调查",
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
        if (path.endsWith("/trajectory/conversations/62") && url.searchParams.get("include") === "round_inputs") {
          expect(url.searchParams.get("tenant_id")).toBe("tenant");
          expect(url.searchParams.get("target_user_id")).toBe("owner");
          const ids = url.searchParams.getAll("trajectory_ids");
          inputPages.push(ids);
          return ok({ items: [...ids].reverse().map((id) => ({
            trajectory_id: id,
            question_preview: id === independentId(3) ? "查看历史订单" : null,
            input_preview: id === independentId(4) ? JSON.stringify({ query: "列出到期账单" }) : null,
          })) });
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
    await button("展开记录").click();
    const group = page.locator(".trajectory-rounds:visible");
    const inner = group.locator(".round-pages");
    await expect(group.locator(".round-entry")).toHaveCount(10);
    expect(await inner.evaluate((el) => el.previousElementSibling?.classList.contains("execution-table"))).toBe(true);
    const headings=group.getByRole("columnheader");
    const thisPage=checkbox("勾选本页");
    await expect(headings.first().getByRole("checkbox")).toHaveAccessibleName("勾选本页");
    await expect(group.getByRole("columnheader",{name:"评价",exact:true})).toBeVisible();
    await expect(group.getByRole("columnheader",{name:"评论",exact:true})).toBeVisible();
    const headerStyle=(el:Element)=>{
      const css=getComputedStyle(el);
      return [css.backgroundColor,css.fontSize,css.fontWeight,css.color,el.getBoundingClientRect().height];
    };
    const mainHeader=page.getByRole("columnheader",{name:"智能体 / 会话",exact:true});
    expect(await headings.nth(1).evaluate(headerStyle)).toEqual(await mainHeader.evaluate(headerStyle));
    const tenth=group.locator(".round-entry").nth(9);
    for (const name of ["版本", "模型", "执行耗时", "总 Token"]) {
      await expect(group.getByRole("columnheader", { name, exact: true })).toBeVisible();
    }
    const rows = group.locator(".round-entry");
    const firstRow = rows.first();
    await expect(firstRow.locator(".round-question")).toContainText("汇总十一月的销售额");
    await expect(firstRow.locator(".round-version")).toHaveText("V7");
    const statusStyle = (el: Element) => {
      const css = getComputedStyle(el);
      return [css.color, css.backgroundColor, css.borderColor, css.borderRadius, css.fontSize, css.padding];
    };
    const success = firstRow.locator(".exec-result .trajectory-status.is-success");
    await expect(success.locator("svg")).toBeVisible();
    expect(await success.evaluate(statusStyle)).toEqual(
      await page.locator(".trajectory-table .trajectory-status.is-success").first().evaluate(statusStyle)
    );
    await expect(tenth.locator(".exec-result .trajectory-status.is-error svg")).toBeVisible();
    await expect(firstRow.locator(".round-models")).toHaveText("DeepSeek-V3, Qwen3");
    await expect(firstRow.locator(".round-duration")).toHaveText("1.25 s");
    await expect(firstRow.locator(".round-tokens")).toHaveText("302");
    await expect(rows.nth(1).locator(".round-duration")).toHaveText("0 s");
    await expect(rows.nth(1).locator(".round-tokens")).toHaveText("0");
    expect(inputPages).toHaveLength(0);
    await expect(tenth.locator(".round-rating")).toContainText("踩");
    await expect(tenth.locator(".round-comment")).toContainText("请核对明细");
    await thisPage.check();
    await expect(checkbox("第 10 次执行")).toBeChecked();
    await expect(checkbox("全选踩")).toHaveJSProperty("indeterminate",true);
    await thisPage.uncheck();
    await expect(checkbox("第 10 次执行")).not.toBeChecked();
    const before = filters.length;
    await checkbox("全选赞").check();
    await checkbox("全选踩").check();
    await expect(checkbox("汇总十一月的销售额")).toBeChecked();
    await expect(checkbox("核对各区域的回款进度")).not.toBeChecked();
    await expect(checkbox("第 10 次执行")).toBeChecked();
    await expect(page.getByText("已选 3 条", {exact:true})).toBeVisible();
    const onlySelected = group.getByRole("switch",{name:"仅看已选"});
    await onlySelected.click();
    await expect(group.locator(".round-entry")).toHaveCount(4);
    await expect(thisPage).toBeVisible();
    await expect(thisPage).toBeChecked();
    await expect(inner).toHaveCount(0);
    await onlySelected.click();
    await expect(inner).toBeVisible();
    await page.setViewportSize({width:390,height:844});
    expect(await group.evaluate(el=>el.scrollWidth<=el.clientWidth)).toBe(true);
    const jump = inner.locator("input");
    await jump.fill("2");
    await jump.press("Enter");
    await expect(group.locator(".round-entry")).toHaveCount(2);
    await expect(checkbox("导出月报摘要")).toBeChecked();
    await expect(checkbox("第 11 次执行")).toBeChecked();
    await checkbox("第 11 次执行").uncheck();
    await expect(checkbox("全选踩")).toHaveJSProperty("indeterminate",true);
    await checkbox("勾选本页").check();
    await expect(checkbox("核对月报差异")).toBeChecked();
    await checkbox("全选赞").uncheck();
    await expect(checkbox("导出月报摘要")).not.toBeChecked();
    await page.setViewportSize({width:1440,height:980});
    await button("收起记录").click();
    await button("展开记录").click();
    await expect(checkbox("第 11 次执行")).toBeChecked();
    expect(filters).toHaveLength(before);
    await button("查看已选").click();
    const preview=page.getByRole("dialog");
    await expect(preview).toContainText("核对月报差异");
    await expect(preview.getByRole("button",{name:"移除",exact:true})).toHaveCount(1);
    await preview.getByRole("button",{name:"移除",exact:true}).click();
    await expect(preview).toHaveCount(0);
    await expect(checkbox("全选踩")).not.toBeChecked();
    await button("更多筛选").click();
    await toggle("失败");
    await expect(button("匹配 1 条")).toBeVisible();
    expect(filters.at(-1)?.searchParams.get("reply_status")).toBe("error");
    await button("匹配 1 条").click();
    await expect(thisPage).toBeVisible();
    await thisPage.check();
    await expect(checkbox("核对原问题")).toBeChecked();
    await thisPage.uncheck();
    await expect(checkbox("核对原问题")).not.toBeChecked();
    await checkbox("核对原问题").check();
    await page.locator(".ant-pagination-item-2").click();
    await button("展开记录").click();
    await expect(firstRow.locator(".round-question span")).toHaveText("订单回款还有哪些未到账？");
    await expect(firstRow.locator(".round-question small")).toHaveText("尚有两笔回款需要核实。");
    await expect(rows.nth(3).locator(".round-question")).toHaveText("查看历史订单");
    await expect(rows.nth(4).locator(".round-question")).toHaveText("列出到期账单");
    await expect(rows.nth(1).locator(".round-question span")).toHaveText("列出逾期超过一周的订单");
    await expect(rows.nth(2).locator(".round-question")).toHaveText("未记录问题");
    await expect(firstRow.locator(".round-version")).toHaveText("草稿");
    await expect(firstRow.locator(".round-models")).toHaveText("Qwen3");
    await expect(firstRow.locator(".round-duration")).toHaveText("2.35 s");
    await expect(firstRow.locator(".round-tokens")).toHaveText("120");
    expect(inputPages).toEqual([Array.from({ length: 8 }, (_, i) => independentId(i + 2))]);
    expect(latest()?.get("include_legacy_feedback")).toBe("true");
    await expect(firstRow.locator(".round-rating")).toHaveText("踩");
    await expect(firstRow.locator(".round-comment")).toHaveText("请核对到账时间");
    await expect(rows.nth(1).locator(".round-rating")).toHaveText("赞");
    await expect(rows.nth(2).locator(".round-rating")).toHaveText("—");
    await checkbox("全选赞").check();
    await expect(checkbox("独立执行 4")).toBeChecked();
    await checkbox("全选赞").uncheck();
    await checkbox("全选踩").check();
    await expect(checkbox("独立执行 3")).toBeChecked();
    await inner.locator(".ant-pagination-item-2").click();
    await expect(checkbox("独立执行 13")).toBeChecked();
    await checkbox("独立执行 13").uncheck();
    await expect(checkbox("全选踩")).toHaveJSProperty("indeterminate", true);
    await expect(firstRow.locator(".round-question span")).toHaveText("把未到账订单按地区汇总");
    expect(inputPages).toHaveLength(1);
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
    await expect(page.getByText(/十一月月报核对.*回复 1/)).toBeVisible();
    await expect(page.getByText(/订单回款.*独立执行 2/)).toBeVisible();
    expect(writes).toEqual([]);
    expect(page.url()).not.toContain(execution.trajectory_id);
    expect(page.url()).not.toContain(encodeURIComponent("核对原问题"));
    await button("开始分析").click();
    await expect(page.getByText(/上游超时/).first()).toBeVisible();
    await checkbox("请求未完成").check();
    await page.locator("summary").filter({ hasText: "查看依据" }).click();
    await page.getByRole("button", { name: /查看原始记录.*查询/ }).click();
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
    await expect(checkbox("独立执行 13")).toBeVisible();
    await page.locator(".round-pages .ant-pagination-item-1").click();
    await expect(checkbox("独立执行 3")).toBeVisible();
    expect(feedbackWrites).toEqual([]);
    await expect(checkbox("独立执行 3")).not.toBeChecked();
    await expect(button("诊断归因")).toBeDisabled();
    await checkbox("独立执行 3").check();
    await expect(page.getByText(/已选 1 条/)).toBeVisible();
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
