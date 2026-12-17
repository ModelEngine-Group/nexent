// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { join } from "node:path";
import { journey } from "../../infra/automation/d4/runner/journey";
import { executeFixedScenario } from "../../infra/automation/d4/runner/scenario";
import { runToken } from "../../infra/automation/d4/runner/runtime-config";
import { loginCurrent } from "../../infra/automation/d4/runner/sessions";
import { ChatPage } from "../../infra/automation/d4/pages/chat.page";
import { resolveReadyAsset } from "../../infra/automation/d4/runner/assets";
import { deploymentCoreSwitch } from "../../infra/automation/d4/runner/deployment-core";

journey("PW-CHAT-03", async (context) => {
  const { page, expect, contract } = context;
  const token = runToken("PW-CHAT-03");
  const chat = new ChatPage(page);
  let agentDisplay = "";
  let planItems = 0;
  let requests = 0;
  let conversationId: number | undefined;
  let ordinaryReply = "";
  const card = () => page.locator('[data-slot="clarification-message"]').last();
  const review = () => card().locator("..");
  const runRequest = () =>
    page.waitForRequest(
      (request) =>
        request.method() === "POST" && request.url().includes("/api/agent/run"),
    );
  page.on("request", (request) => {
    if (request.method() === "POST" && request.url().includes("/api/agent/run"))
      requests++;
  });
  contract.deferCleanup(async () => {
    if (conversationId)
      await chat.captureConversationState(
        join(contract.caseDir, "conversation-state.json"),
        `SIMPLE-${token}`,
      );
  });
  await executeFixedScenario(context, {
    preconditions: [
      async () => {
        await loginCurrent(page, "tenant_a_admin");
        agentDisplay = await chat.openPreparedAgent("d4_chat", "PW-CHAT-03");
        return `selected planning-capable published Agent ${agentDisplay}`;
      },
      async () => `owned release-coordination task PLAN-${token}`,
      async () => {
        const deployment = deploymentCoreSwitch(
          page,
          process.env.NEXENT_BASE_URL || "http://localhost:3000",
        );
        const core =
          process.env.NEXENT_CORE_PHASE === "jiuwen" ? "jiuwen" : "smolagents";
        await deployment.select(core);
        const id = Number(
          resolveReadyAsset("agents", "d4_chat_id", "PW-CHAT-03"),
        );
        expect(Number.isSafeInteger(id) && id > 0).toBe(true);
        const updated = await page.request.post("/api/agent/update", {
          data: { agent_id: id, max_steps: 20 },
        });
        expect(updated.ok()).toBe(true);
        const readBack = await page.request.post("/api/agent/search_info", {
          data: { agent_id: id, version_no: 0 },
        });
        expect(readBack.ok()).toBe(true);
        const payload = await readBack.json();
        const saved = payload.data ?? payload;
        expect(saved.agent_id).toBe(id);
        expect(saved.max_steps).toBe(20);
        const published = await page.request.post(`/api/agent/${id}/publish`, {
          data: {
            version_name: `planning-${token}`,
            release_note: "Owned Planning turn budget",
          },
        });
        expect(published.ok()).toBe(true);
        await page.reload({ waitUntil: "domcontentloaded" });
        await chat.openPreparedAgent("d4_chat", "PW-CHAT-03");
        return `verified runner-managed ${core} deployment through Gateway`;
      },
    ],
    steps: [
      async () => {
        await expect(
          page.getByRole("button", { name: "规划模式", exact: true }),
        ).toHaveCount(0);
        return `opened ${agentDisplay} without a manual Planning control`;
      },
      async () => {
        await chat.startMessage(
          `请先调查并提出软件发布协调执行计划供我确认，不要开始实施。计划包含输入核对、风险检查、验证和发布报告，执行时逐项详细分析并使用进度工具。最终标记PLAN-${token}。`,
        );
        conversationId = chat.registerOwnedConversation("PW-CHAT-03");
        await chat.waitForCompletion();
        await expect(card()).toBeVisible();
        const plan = page.getByRole("region", { name: "执行计划" });
        planItems = await plan.locator("li").count();
        expect(planItems).toBeGreaterThan(0);
        await expect(plan.locator("li .line-through")).toHaveCount(0);
        return "proposal completed with pending plan and review card before execution";
      },
      async () => {
        await expect(
          card().getByRole("textbox", { name: "计划标题", exact: true }),
        ).toHaveCount(0);
        const finalTitle = `REVISED-${token}`;
        const before = requests;
        await card()
          .getByRole("radio", { name: "提出修改意见", exact: true })
          .check();
        await card()
          .getByRole("textbox", { name: /^修改意见/ })
          .fill(
            `只修改方案，不执行。标题改为${finalTitle}，保持步骤数量、顺序和主要内容；重新生成完整计划后等我确认。`,
          );
        expect(requests).toBe(before);
        const revisionRequest = runRequest();
        await card()
          .getByRole("button", { name: "提交并继续", exact: true })
          .click();
        const revisionBody = (await revisionRequest).postDataJSON();
        expect(revisionBody.enable_plan).toBe(true);
        expect(
          revisionBody.clarification_response.answers.some(
            (answer: { value: unknown }) => answer.value === "revise_plan",
          ),
        ).toBe(true);
        await chat.waitForCompletion();
        expect(requests).toBe(before + 1);
        await expect(review()).toContainText(finalTitle, { timeout: 180000 });
        await expect(
          page
            .getByRole("region", { name: "执行计划" })
            .locator("li .line-through"),
        ).toHaveCount(0);
        await card()
          .getByRole("radio", { name: "执行计划", exact: true })
          .check();
        const executionRequest = runRequest();
        await card()
          .getByRole("button", { name: "提交并继续", exact: true })
          .click();
        const body = (await executionRequest).postDataJSON();
        expect(requests).toBe(before + 2);
        expect(
          body.clarification_response.answers.some(
            (answer: { value: unknown }) =>
              typeof answer.value === "string" &&
              answer.value.includes(finalTitle),
          ),
        ).toBe(true);
        return "feedback generated a fresh pending plan, followed by a separate explicit confirmation run";
      },
      async () => {
        const plan = page.getByRole("region", { name: "执行计划" });
        await expect(plan).toContainText(`REVISED-${token}`, {
          timeout: 180000,
        });
        await expect
          .poll(async () => plan.locator("li .line-through").count(), {
            timeout: 300000,
          })
          .toBeGreaterThan(0);
        await expect(
          page.locator('[data-slot="clarification-message"]'),
        ).toHaveCount(2);
        return "confirmed plan started and progress advanced without another confirmation card";
      },
      async () => {
        await chat.stopGeneration();
        const title = await chat.currentThreadTitle();
        await page.reload({ waitUntil: "domcontentloaded" });
        await chat.openThread(title);
        const plan = page.getByRole("region", { name: "执行计划" });
        await expect(plan).toBeVisible({ timeout: 120000 });
        await expect(plan.locator("li")).toHaveCount(planItems);
        return "Stop and refresh restored actual progress without completing unfinished work";
      },
      async () => {
        await chat.sendAndWait(
          `请先提出一个新的部署报告计划供我选择，暂不执行。报告最终只需返回DIRECT-${token}。`,
          300000,
          { confirmAbortedRunInHistory: true },
        );
        await card()
          .getByRole("radio", { name: "不使用plan执行", exact: true })
          .check();
        const pending = runRequest();
        await card()
          .getByRole("button", { name: "提交并继续", exact: true })
          .click();
        expect((await pending).postDataJSON().enable_plan).toBe(false);
        await chat.waitForCompletion();
        await expect(chat.assistantMessages().last()).toContainText(
          `DIRECT-${token}`,
        );
        return "execute without plan sent a new ordinary run with enable_plan=false and completed the task";
      },
      async () => {
        await chat.sendAndWait(
          "请提出一份新的协同调查执行计划供我审核，暂不执行。",
        );
        const before = requests;
        await card().getByRole("button", { name: "取消", exact: true }).click();
        await expect(
          page.getByRole("status").filter({ hasText: "已取消本次计划操作" }),
        ).toBeVisible();
        expect(requests).toBe(before);
        await page.reload({ waitUntil: "domcontentloaded" });
        expect(requests).toBe(before);
        return "cancel stayed local and refresh did not execute the proposal";
      },
      async () => {
        const response = await chat.sendAndWait(
          `只回答SIMPLE-${token}，无需任何计划或工具。`,
        );
        await expect(response).toContainText(`SIMPLE-${token}`);
        ordinaryReply = await response.innerText();
        return "ordinary follow-up completed naturally without manual mode switching";
      },
      async () => {
        const revisionTitle = `MAJOR-${token}`;
        await chat.startMessage(
          `请进行一次受控的计划重规划演练，所有工作只做文字分析、不生成文件。初始计划我已批准：a分析Linux兼容性、b输出报告。先create_plan免确认登记，实际分析并用update_plan将a标为completed。随后发现新增Windows适配这一重大范围变化：必须用update_plan调整为包含原a/b和新c（Windows验证）的完整计划，标题${revisionTitle}，默认重新确认并停止；此时不要执行b/c。已完成a的ID和内容保持不变。`,
        );
        await chat.waitForCompletion();
        await expect(card()).toBeVisible();
        await expect(
          review().getByText(revisionTitle, { exact: true }),
        ).toBeVisible();
        await expect(
          review().getByText("已完成", { exact: true }),
        ).toBeVisible();
        const before = requests;
        const request = runRequest();
        await card()
          .getByRole("button", { name: "提交并继续", exact: true })
          .click();
        const body = (await request).postDataJSON();
        expect(body.enable_plan).toBe(true);
        const content = body.clarification_response.answers.find(
          (item: { questionId: string }) =>
            item.questionId.startsWith("plan_content_"),
        );
        expect(
          JSON.parse(content.value).steps.some(
            (step: { status?: string }) => step.status === "completed",
          ),
        ).toBe(true);
        await chat.waitForCompletion();
        expect(requests).toBe(before + 1);
        await expect(
          card().getByRole("button", { name: "已提交", exact: true }),
        ).toBeDisabled();
        const finalPlan = page.getByRole("region", { name: "执行计划" });
        await expect(finalPlan.locator("li .line-through")).not.toHaveCount(0);
        return "major update_plan revision reconfirmed through ordinary run, retaining completed work";
      },
    ],
    assertions: [
      async () => {
        expect(planItems).toBeGreaterThan(0);
        return "ordinary request exposed a pending plan for review";
      },
      async () => {
        expect(requests).toBeGreaterThanOrEqual(6);
        return "execute and direct used ordinary runs while cancel used none";
      },
      async () => {
        expect(ordinaryReply).toContain(`SIMPLE-${token}`);
        return "Stop/history/direct/cancel did not prevent a normal follow-up";
      },
      async () => {
        await expect(
          card().getByRole("button", { name: "已提交", exact: true }),
        ).toBeDisabled();
        await expect(
          page
            .getByRole("region", { name: "执行计划" })
            .locator("li .line-through"),
        ).not.toHaveCount(0);
        return "major candidate confirmation retained real completed progress";
      },
    ],
  });
});
