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
  const writes: string[] = [];
  const issue = {
    id: "1.1",
    phenomenon: "首次查询失败",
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
        if(path==="/api/evolution/tasks/preview"){
          previews.push(req.postDataJSON());
          return route.fulfill({json:{can_start:true,reasons:[],validation_missing:["target_and_control"],resolved_components:["prompt"],component_options:[{component:"prompt",available:true,target_count:1}],config_digest:"preview"}});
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
        if (path.endsWith("/trajectory/records"))
          return route.fulfill({
            json: {
              data: {
                items: sources.map((s, i) => ({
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
          return route.fulfill({
            json: {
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
                status: i ? "failed" : "findings",
                segments: [{...source,agent_id:"42",agent_version_no:7,complete:true}],
                findings: i ? [] : [issue],
                missing: i ? ["analysis_failed"] : [],
              })),
            },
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
    await page.goto("/zh/evaluation");
    await expect(
      page.getByRole("tab", { name: "评测", exact: true }),
    ).toHaveAttribute("aria-selected", "true");
    await page.getByRole("tab", { name: "诊断归因" }).click();
    for (const name of ["Audit0", "Audit1"]) {
      await page
        .locator(".ant-select")
        .filter({ hasText: "选择执行或回复，可多选" })
        .getByRole("combobox")
        .click();
      await page
        .locator(".ant-select-item-option-content")
        .filter({ hasText: name })
        .click();
    }
    expect(writes).toEqual([]);
    await page.getByRole("button", { name: "开始分析" }).click();
    await expect(page.getByText("未能完成调查，请重试")).toBeVisible();
    await page.getByText("服务超时").first().click();
    await page.getByRole("checkbox", { name: "首次查询失败" }).check();
    await expect(page.getByText("已选问题 1")).toBeVisible();
    expect(page.url()).not.toContain("a0000000");
  });
  await contract.step(contract.expectedIds("steps")[1],async()=>{
    await page.getByRole("button",{name:"从已选问题发起优化"}).click();
    await expect(page.getByText("正式验证还需目标题和独立对照题。")).toBeVisible();
    await page.getByRole("button",{name:"取消",exact:true}).click();
    await page.getByRole("button", { name: "关闭并清空" }).click();
  });
  await contract.assertion(contract.expectedIds("assertions")[0], async () => {
    await expect(page.getByRole("button", { name: "开始分析" })).toBeDisabled();
    await expect(page.getByText("服务超时")).toHaveCount(0);
    expect(writes).toEqual(["/api/attribution/analyze"]);
  });
  await contract.assertion(contract.expectedIds("assertions")[1],async()=>{
    expect(previews).toEqual([expect.objectContaining({agent_id:42,agent_version_no:7,trace_sources:[sources[0]],issues:[expect.objectContaining({cause:issue.cause,evidence:[{trajectory_id:sources[0].trajectory_id,node_id:"lookup",span_id:"span",trace_id:"trace"}]})]})]);
    expect(writes).toEqual(["/api/attribution/analyze"]);
  });
});
