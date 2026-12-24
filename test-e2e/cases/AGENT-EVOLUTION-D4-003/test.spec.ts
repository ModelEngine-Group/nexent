// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";
import { installTrajectoryFixture } from "../../infra/automation/d4/fixtures/trajectory";

journey("AGENT-EVOLUTION-D4-003", async ({ page, contract }) => {
  const sources = [1, 2].map((id) => ({
    conversation_id: id,
    trajectory_id: "a0000000-0000-4000-8000-00000000000" + id,
  }));
  const previews: unknown[] = [];
  let saved: unknown;
  let running = true;
  const inProgress = {
    request: { sources, mode: "auto", objective: "" },
    report: { history_id: 1, job_status: "running", processed: 1, items: [], title: "后台调查" },
  };
  const writes: string[] = [];
  const issue = {
    id: "1.1",
    phenomenon: "首次查询失败",
    agent_id:42, agent_version_no:7,
    cause: "服务超时",
    impact: "已恢复",
    alternative: "网络中断",
    expected: "正常响应",
    verification: "核对结果",
    evidence: [
      { ...sources[0], node_id: "lookup", trace_id:"trace", span_id:"span", name: "查询", recovered_by: "retry" },
    ],
    counterevidence: [],
    missing: [],
  };
  const cases=[21,22].map(id=>({agent_evaluation_id:10,agent_evaluation_case_id:id}));
  const evaluation={
    request:{sources:cases,mode:"auto",objective:""},
    report:{history_id:2,title:"免邮门槛",create_time:"2026-12-18T02:54:33Z",
      agents:["Audit0"], method:"jiuwen_rsi",counts:{cases:2},groups:[],
      evaluation:{agent_id:42,agent_version_no:7,status:"COMPLETED",agent_evaluation_id:10,
        evaluation_set_id:8,evaluator_config:{evaluator_ids:[4,5]}},
      tasks:{"1.1":[{task_id:46,status:"VALIDATED"},{task_id:45,status:"NO_IMPROVEMENT"},{task_id:44,status:"FAILED"}]},
      items:cases.map((source,i)=>({source, evaluation_set_case_id:101+i, status:"findings",missing:[],segments:[],
        question:"第"+(i+1)+"题",answer:"10",reference:"0",
        findings:[{...issue,id:(i+1)+".1",phenomenon:["门槛错误","基数错误"][i],cause:"member_harness",
          expected:"",verification:"重新计算",evidence:[source]}]}))
    }
  };
  await contract.precondition(
    contract.expectedIds("preconditions")[0],
    async () => {
      await installTrajectoryFixture(page, (request, status) =>
        contract.expectMock5xx(request, status),
      );
      await page.route("**/api/**", async (route) => {
        const req = route.request(),
          path = new URL(req.url()).pathname;
        if(path==="/api/agent/42/versions") return route.fulfill({json:{items:[{version_no:7,status:"PUBLISHED"}]}});
        if(path==="/api/agent/published_list") return route.fulfill({json:{items:[{agent_id:42,name:"Audit0"}]}});
        if(path==="/api/evaluation-sets/trace-preview") return route.fulfill({json:{
          drafts:[{source:sources[0],inputs:{query:"首次查询失败"},label:{answer:""}}],missing:[]
        }});
        if(path==="/api/evolution/tasks/preview"){
          previews.push(req.postDataJSON());
          return route.fulfill({json:{can_start:true,reasons:[],validation_missing:req.postDataJSON().trace_sources?["target_and_control"]:[],resolved_components:["prompt"],component_options:[{component:"prompt",available:true,target_count:1}],config_digest:"preview"}});
        }
        if (
          [
            "/api/agent-evaluations",
            "/api/evaluators",
            "/api/evaluation-sets",
            "/api/model/list",
          ].includes(path)
        )
          return route.fulfill({ json: { data: [] } });
        if (path.endsWith("/user/current_user_info"))
          return route.fulfill({
            json: {
              data: {
                user: {
                  user_id: "administrator",
                  user_email: "fixture@example.test",
                  tenant_id: "tenant",
                  user_role: "OPS",
                  roles: ["OPS", "DEV"],
                  group_ids: [],
                  permissions: [],
                  accessiblePages: ["/", "/evaluation", "/observability","/evolution"],
                },
              },
            },
          });
        if(path.endsWith("/attribution/history/2"))return route.fulfill({json:evaluation});
        if(path.endsWith("/attribution/history") && new URL(req.url()).searchParams.get("keyword")==="免邮")
          return route.fulfill({json:{total:1,items:[{history_id:2,title:"免邮门槛",create_time:evaluation.report.create_time,summary:{cases:2,findings:2}}]}});
        if (path.endsWith("/attribution/history")) {
          const items = saved ? [
            {
              history_id: 1, create_time: "2026-12-18T12:00:00Z",
              ...(running ? { job_status: "running", title: "后台调查", summary: { executions: 2 } }
                : { summary: { executions: 2, failed: 1, findings: 1 } }),
            },
            { history_id: 2, title: "旧报告", create_time: evaluation.report.create_time, summary: { cases: 2, findings: 2 } },
          ] : [];
          return route.fulfill({ json: { total: items.length, items } });
        }
        if (path.endsWith("/attribution/history/1"))
          return route.fulfill({ json: running ? inProgress : saved });
        const stats = {mean_ms:10,p50_ms:10,p90_ms:10,p99_ms:10,sample_count:2};
        if (path.endsWith("/trajectory/records") && !new URL(req.url()).searchParams.has("facet"))
          return route.fulfill({
            json: {
              data: {
                total:2,page:1,page_size:10,matched_reply_count:0,independent_execution_count:2,
                summary:{conversation_count:2,duration:stats,conversation_duration:stats,ttft:stats,coverage:{complete:true}},
                items: sources.map((s, i) => ({
                  tenant_id:"tenant",user_id:"owner",user_name:"Owner",root_agent_id:"42",
                  models:[],round_count:1,status:"success",availability:"available",started_at:"2026-12-18T01:00:00Z",
                  conversation_title:"Audit"+i,
                  independent_executions:[{trajectory_id:s.trajectory_id,turn_no:1,status:"success",agent_version_no:7}],
                  matched_replies:[],
                  ...s,
                  conversation_id: String(s.conversation_id),
                  root_agent_name: "Audit" + i,
                  root_agent_version_no: 7,
                  coverage: { complete: true },
                })),
              },
            },
          });
        if (
          req.method() !== "GET" &&
          /attribution|evolution|evaluation/.test(path)
        )
          writes.push(path);
        if (path.endsWith("/attribution/analyze")) {
          expect(req.postDataJSON().sources).toEqual(sources);
          const report = {
              history_id:1,
              method: "trace_agent",
              counts: {
                replies: 0,
                executions: 2,
                failed: 1,
                insufficient_evidence: 0,
              },
              groups: [
                {
                  agent_id: 42,
                  agent_version_no: 7,
                  cause: issue.cause,
                  affected: 1,
                  finding_ids: ["1.1"],
                },
              ],
              items: sources.map((source, i) => ({
                source,
                title:"Audit"+i,
                statistics:{duration_ms:500},
                status: i ? "failed" : "findings",
                segments: [{...source,agent_id:"42",agent_version_no:7,complete:true}],
                findings: i ? [] : [issue],
                missing: i ? ["analysis_failed"] : ["E3 执行记录缺少输出"],
              })),
            };
          saved = {report,request:req.postDataJSON()};
          expect(new URL(req.url()).searchParams.get("background")).toBe("true");
          return route.fulfill({status: 202, json: inProgress.report});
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
    await page.goto("/zh/evaluation");
    await expect(
      page.getByRole("tab", { name: "评测", exact: true }),
    ).toHaveAttribute("aria-selected", "true");
    await page.getByRole("tab", { name: "诊断归因" }).click();
    await expect(page.getByText("选择执行或回复，可多选")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "前往可观测中心" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "开始分析" })).toHaveCount(0);
    await page.getByRole("link", { name: "从评测报告选择" }).click();
    await expect(page.getByRole("tab", { name: "评测", exact: true })).toHaveAttribute("aria-selected", "true");
    await page.getByRole("tab", { name: "诊断归因" }).click();
    await page.getByRole("link", { name: "从可观测中心选择" }).click();
    await expect(page.getByRole("checkbox",{name:"选中本页回复"}).first()).toBeEnabled();
    await page.getByRole("checkbox",{name:"选中本页回复"}).first().check();
    await page.getByRole("button",{name:"诊断归因"}).click();
    await expect(page.getByText(/Audit0/).first()).toBeVisible();
    await expect(page.getByRole("button", { name: "返回可观测中心" })).toBeVisible();
    await expect(page.getByRole("link", { name: "从评测报告选择" })).toHaveCount(0);
    expect(writes).toEqual([]);
    await page.getByRole("button", { name: "开始分析" }).click();
    await expect(page.getByText("已处理 1 / 2 条记录")).toBeVisible();
    await page.reload();
    await expect(page.getByText("已处理 1 / 2 条记录")).toBeVisible();
    await page.getByRole("button", { name: /旧报告/ }).click();
    await expect(page.getByRole("heading", { name: "免邮门槛" })).toBeVisible();
    running = false;
    const finished = page.getByRole("button", { name: /查看报告/ });
    await expect(finished).toBeVisible();
    await expect(page.getByRole("heading", { name: "免邮门槛" })).toBeVisible();
    await finished.click();
    await expect(page.getByText("未能完成调查，请重试")).toBeVisible();
    await expect(page.getByText("服务超时").first()).toBeVisible();
    await page.getByRole("checkbox", { name: "首次查询失败" }).check();
    await expect(page.getByText("已选问题 1")).toBeVisible();
    expect(page.url()).not.toContain("a0000000");
  });
  await contract.step(contract.expectedIds("steps")[1],async()=>{
    await page.getByRole("button",{name:"发起离线演进"}).click();
    await expect(page.getByText("请至少添加一条不同的回归用例，检查其他场景是否受影响。")).toBeVisible();
    await expect(page.getByRole("button",{name:"生成演进草稿"})).toHaveCount(0);
    await expect(page.getByRole("button",{name:"开始演进"})).toBeDisabled();
    await expect(page.getByRole("button",{name:"从历史对话选择"})).toBeVisible();
    await page.getByRole("button",{name:"取消",exact:true}).click();
    await expect(page.getByRole("button", { name: /更多操作|关闭并清空/ })).toHaveCount(0);
    await page.getByRole("button", { name: "重新分析" }).click();
    await expect(page.getByText("分析来源 (1)")).toBeVisible();
    await expect(page.getByText(/Audit1/).first()).toBeVisible();
    await expect(page.getByText("服务超时")).toHaveCount(0);
    await page.getByRole("button", { name: "取消", exact: true }).click();
    await expect(page.getByText("已选问题 0")).toBeVisible();
    await expect(page.getByRole("button", { name: "开始分析" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "返回可观测中心" })).toHaveCount(0);
    await page.getByRole("button",{name:/查看报告/}).click();
    await expect(page.getByText("服务超时").first()).toBeVisible();
    await expect(page.getByText("分析来源", {exact:false})).toHaveCount(0);
    await expect(page.getByText("预期结果（AI 推断）")).toBeVisible();
    await expect(page.getByText("E3 执行记录缺少输出")).toBeHidden();
    await page.getByText("查看依据",{exact:true}).first().click();
    await expect(page.getByText("E3 执行记录缺少输出")).toBeVisible();
    await expect(page.getByRole("button", { name: /查看原始记录.*查询/ }).first()).toBeVisible();
    await expect(page.getByText("技术详情")).toHaveCount(0);
    await expect(page.getByText("更多分析与验证建议")).toHaveCount(0);
    await expect(page.getByText(/总耗时.*500/)).toHaveCount(0);
  });
  await contract.step(contract.expectedIds("steps")[2],async()=>{
    const advanced = page.getByRole("button", { name: /高级筛选/ });
    const agent = page.getByPlaceholder("搜索智能体名称");
    await expect(advanced).toHaveAttribute("aria-expanded", "false");
    await expect(agent).not.toBeVisible();
    await advanced.click();
    await expect(agent).toBeVisible();
    await agent.fill("Audit0");
    await advanced.click();
    await expect(advanced).toContainText("1");
    await expect(agent).not.toBeVisible();
    await page.getByPlaceholder("搜索原始问题、标题或原因").fill("免邮");
    await page.getByRole("button",{name:/免邮门槛/}).click();
    await expect(page.getByRole("link",{name:/验证通过/})).toHaveAttribute("href",/evolution\/46$/);
    await expect(page.getByRole("link", { name: /查看任务/ })).toHaveCount(1);
    await expect(page.getByRole("link", { name: /未改善|演进失败/ })).toHaveCount(0);
    await page.getByRole("button", { name: "历史任务" }).click();
    await expect(page.getByRole("link", { name: /未改善/ })).toHaveAttribute("href", /evolution\/45$/);
    await expect(page.getByRole("link", { name: /演进失败/ })).toHaveAttribute("href", /evolution\/44$/);
    await page.getByText("实际回答").first().click();
    await expect(page.getByRole("link", { name: /未改善|演进失败/ })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /更多操作|关闭并清空|重新分析/ })).toHaveCount(0);
    await expect(page.getByText("member_harness")).toHaveCount(0);
    const local = await page.evaluate(() => new Date("2026-12-18T02:54:33Z").toLocaleString());
    await expect(page.getByText(local, {exact:false})).toBeVisible();
    for (const name of ["用户问题", "实际回答", "参考答案", "失败原因"]) {
      await expect(page.getByText(name, {exact:true})).toHaveCount(2);
    }
    await expect(page.getByText("第2题",{exact:true})).toHaveCount(1);
    await expect(page.getByText("基数错误",{exact:true})).toBeVisible();
    await expect(page.getByText(/分析来源/)).toHaveCount(0);
    await page.getByRole("checkbox",{name:"门槛错误"}).check();
    for (const summary of await page.getByText("查看依据",{exact:true}).all()) await summary.click();
    await expect(page.getByRole("button",{name:/查看原始记录.*评测题/})).toHaveCount(2);
    await expect(page.getByRole("checkbox",{name:"门槛错误"})).toBeChecked();
    await page.getByRole("checkbox",{name:"基数错误"}).check();
    await expect(page.getByText("已选问题 2")).toBeVisible();
    await page.getByRole("button",{name:"发起离线演进"}).click();
    await expect(page.getByRole("button",{name:"启动演进",exact:true})).toBeEnabled();
    await page.getByRole("button",{name:"取消",exact:true}).click();
  });
  await contract.assertion(contract.expectedIds("assertions")[0], async () => {
    expect(writes).toEqual(["/api/attribution/analyze"]);
    await expect(page.getByPlaceholder("搜索原始问题、标题或原因")).toHaveValue("免邮");
    await page.getByRole("button", { name: /高级筛选/ }).click();
    await expect(page.getByPlaceholder("搜索智能体名称")).toHaveValue("Audit0");
  });
  await contract.assertion(contract.expectedIds("assertions")[1], async () => {
    expect(previews[0]).toMatchObject({agent_id:42,agent_version_no:7,diagnosis:{history_id:1,finding_ids:["1.1"]},trace_sources:[sources[0]],issues:[expect.objectContaining({cause:issue.cause,evidence:[{trajectory_id:sources[0].trajectory_id,node_id:"lookup",span_id:"span",trace_id:"trace"}]})]});
    expect(writes).toEqual(["/api/attribution/analyze"]);
  });
  await contract.assertion(contract.expectedIds("assertions")[2], async () => {
    expect(previews).toHaveLength(2);
    expect(previews[1]).toMatchObject({agent_id:42,agent_version_no:7,source_evaluation_id:10,evaluation_set_id:8,focus_case_ids:[101,102],
      primary_evaluator_id:4,required_evaluator_ids:[5],diagnosis:{history_id:2,finding_ids:["1.1","2.1"]}});
    expect(previews[1]).not.toHaveProperty("case_ids");
    expect(writes).toEqual(["/api/attribution/analyze"]);
  });
});
