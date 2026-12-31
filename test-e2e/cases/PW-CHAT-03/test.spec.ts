// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { join } from "node:path";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { journey } from "../../infra/automation/d4/runner/journey";
import { executeFixedScenario } from "../../infra/automation/d4/runner/scenario";
import { runToken } from "../../infra/automation/d4/runner/runtime-config";
import { loginCurrent } from "../../infra/automation/d4/runner/sessions";
import { ChatPage } from "../../infra/automation/d4/pages/chat.page";
import { registerReadyAsset } from "../../infra/automation/d4/runner/assets";
import { deploymentCoreSwitch } from "../../infra/automation/d4/runner/deployment-core";

journey("PW-CHAT-03", async (context) => {
  const { page, expect, contract } = context;
  const token = runToken("PW-CHAT-03");
  const checkpointMarker = `STOP-${token}`;
  const checkpointLog = process.env.NEXENT_TEST_MCP_WIRE_LOG;
  const checkpointState = () => {
    if (!checkpointLog || !existsSync(checkpointLog)) return "waiting";
    const content = readFileSync(checkpointLog, "utf8");
    for (const line of content.split("\n").slice(0, -1).reverse()) {
      const entry = JSON.parse(line);
      if (
        entry.tool === "planning_stop_checkpoint" &&
        entry.arguments?.marker === checkpointMarker
      ) {
        return entry.result;
      }
    }
    return "waiting";
  };
  const chat = new ChatPage(page);
  let agentDisplay = "";
  let planItems = 0;
  let requests = 0;
  let conversationId: number | undefined;
  let ordinaryReply = "";
  const ownedRunIds = new Set<string>();
  const cards = page.locator('[data-slot="clarification-message"]');
  const card = () => cards.last();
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
  page.on("response", (response) => {
    if (
      response.request().method() !== "POST" ||
      !response.url().includes("/api/agent/run") ||
      response.status() !== 200
    )
      return;
    const headers = response.headers();
    const runId = headers.run_id || headers["x-agentos-run-id"];
    if (runId && /^[0-9a-f]{32}$/.test(runId)) ownedRunIds.add(runId);
  });
  contract.deferCleanup(async () => {
    if (!conversationId) return;
    try {
      await chat.captureConversationState(
        join(contract.caseDir, "conversation-state.json"),
        `SIMPLE-${token}`,
      );
    } finally {
      // Use real same-origin browser requests; bare HTTP clients have no browser session proof.
      const identity = await page.evaluate(async () => {
        const response = await fetch("/api/user/current_user_info");
        return { ok: response.ok, payload: await response.json() };
      });
      expect(identity.ok).toBe(true);
      const info = identity.payload.data;
      expect(info).toBeTruthy();
      const userId = String(
        info.user?.user_id || info.user?.id || info.user_id || "",
      );
      expect(userId).toMatch(/^[A-Za-z0-9_-]+$/);
      expect(ownedRunIds.size).toBeGreaterThan(0);
      for (const runId of ownedRunIds) {
        const prefix = `workspace/${userId}/${runId}/outputs/`;
        const listed = await page.evaluate(async (ownedPrefix) => {
          const params = new URLSearchParams({
            prefix: ownedPrefix,
            limit: "0",
            include_urls: "false",
          });
          const response = await fetch("/api/file/storage?" + params);
          return { ok: response.ok, files: (await response.json()).files };
        }, prefix);
        expect(listed.ok).toBe(true);
        const files = listed.files;
        expect(Array.isArray(files)).toBe(true);
        for (const file of files) {
          expect(typeof file.key).toBe("string");
          expect(file.key.startsWith(prefix)).toBe(true);
          expect(
            file.key
              .split("/")
              .every((part: string) => part && part !== "." && part !== ".."),
          ).toBe(true);
          registerReadyAsset(
            "owned_attachments",
            file.key,
            file.key,
            "PW-CHAT-03",
            {
              service: "config",
              identity: "tenant_a_admin",
              method: "DELETE",
              path:
                "/file/storage/" +
                file.key.split("/").map(encodeURIComponent).join("/"),
              allowed_statuses: [200, 404],
            },
          );
        }
      }
    }
  });
  type Step = { id: string; title: string; status: string };
  type Plan = { plan_id: string; steps: Step[] };
  const persistedPlans = async () => {
    const plans: Plan[] = [];
    for (const message of await chat.persistedMessages()) {
      if (message.role !== "assistant" || !Array.isArray(message.message))
        continue;
      for (const unit of message.message) {
        if (unit.type !== "plan" && unit.type !== "plan_step_update") continue;
        const payload =
          typeof unit.content === "string"
            ? JSON.parse(unit.content)
            : unit.content;
        if (unit.type === "plan") {
          expect(Array.isArray(payload.steps)).toBe(true);
          plans.push(structuredClone(payload));
        } else {
          const current = plans.at(-1);
          expect(
            current,
            "progress must follow an actual plan snapshot",
          ).toBeTruthy();
          const step = current!.steps.find(
            (item) => item.id === payload.step_id,
          );
          expect(step, "progress must target a known step").toBeTruthy();
          step!.status = payload.status;
        }
      }
    }
    expect(plans.length).toBeGreaterThan(0);
    return plans;
  };
  const visibleSteps = () =>
    page
      .getByRole("region", { name: "执行计划" })
      .locator("li")
      .evaluateAll((items) =>
        items.map((item) => ({
          title: item.querySelector("[title]")?.getAttribute("title"),
          completed: Boolean(item.querySelector(".line-through")),
        })),
      );
  const projectedSteps = (plan: Plan) =>
    plan.steps.map((step) => ({
      title: step.title,
      completed: step.status === "completed",
    }));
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
        expect(checkpointLog, "runner-owned MCP wire log path").toBeTruthy();
        await chat.startMessage(
          `请先提出软件发布协调计划供我确认，暂不执行。材料：API v1的/status返回status=ok，v2增加可选api_version=2；UI当前只读status，新版需显示api_version并对v1回退为1；SQLite orders(id,status)有(1,open)/(2,closed)两行，迁移新增可空processed_at，回滚保留原有行。验收是v1/v2兼容、迁移及回滚不丢数据。计划依次包含输入核对、受控暂停检查、风险检查与样例推导、内联发布报告。确认后每完成一项就单独调用一次 update_plan 并等待返回，再开始下一项。更新输入核对的进度后，单独调用测试工具 planning_stop_checkpoint，参数 marker="${checkpointMarker}"，等工具返回后才能更新该检查项的进度。不得在确认前调用测试工具，也不得在同一轮或代码块中批量更新多项。其余全部是文字分析，不运行命令、不写文件、不访问其他服务，也无需实际仓库。最终标记PLAN-${token}。`,
        );
        conversationId = chat.registerOwnedConversation("PW-CHAT-03");
        await chat.waitForCompletion();
        await expect(card()).toBeVisible();
        const plan = page.getByRole("region", { name: "执行计划" });
        planItems = await plan.locator("li").count();
        expect(planItems).toBeGreaterThan(0);
        await expect(plan.locator("li .line-through")).toHaveCount(0);
        expect(checkpointState()).toBe("waiting");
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
        await expect.poll(checkpointState, { timeout: 180000 }).toBe("started");
        return "confirmed plan started and progress advanced without another confirmation card";
      },
      async () => {
        expect(checkpointState()).toBe("started");
        const completedBeforeStop = (await visibleSteps())
          .filter((step) => step.completed)
          .map((step) => step.title);
        await chat.stopGeneration();
        const stoppedPlan = (await persistedPlans()).at(-1)!;
        writeFileSync(
          join(contract.caseDir, "stopped-plan-oracle.json"),
          JSON.stringify(
            {
              conversation_id: conversationId,
              plan: stoppedPlan,
            },
            null,
            2,
          ),
        );
        expect(
          stoppedPlan.steps.some((step) => step.status !== "completed"),
        ).toBe(true);
        for (const title of completedBeforeStop)
          expect(
            stoppedPlan.steps.some(
              (step) => step.title === title && step.status === "completed",
            ),
          ).toBe(true);
        const title = await chat.currentThreadTitle();
        await page.reload({ waitUntil: "domcontentloaded" });
        await chat.openThread(title);
        const plan = page.getByRole("region", { name: "执行计划" });
        await expect(plan).toBeVisible({ timeout: 120000 });
        await expect(plan.locator("li")).toHaveCount(planItems);
        await expect.poll(visibleSteps).toEqual(projectedSteps(stoppedPlan));
        await page.screenshot({
          path: join(contract.caseDir, "stopped-plan-restored.png"),
        });
        return "Stop and refresh restored actual progress without completing unfinished work";
      },
      async () => {
        const previousCards = await cards.count();
        await chat.sendAndWait(
          `开始一项新的发布审核任务。材料：旧客户端只识别status，新客户端还读api_version，历史订单必须在升级和回滚后保留。交付物是兼容性矩阵、迁移与回滚风险表、逐项验收结论，全部基于这些材料做文字分析，不运行命令、不写文件。先提出待确认的执行计划，暂不执行。实际完成报告时在结尾标记DIRECT-${token}。`,
          300000,
          { confirmAbortedRunInHistory: true },
        );
        await expect(cards).toHaveCount(previousCards + 1);
        const direct = card().getByRole("radio", { name: "不使用plan执行", exact: true });
        await expect(direct).toBeEnabled();
        await direct.check();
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
        const previousCards = await cards.count();
        await chat.sendAndWait(
          "基于本会话已给定的API v1/v2、UI兼容和SQLite迁移材料，提出一份新的发布风险调查执行计划供我审核。调查目标是旧客户端兼容、迁移不丢行及回滚可逆；全部工作仅对给定材料做文字推导，无需新仓库或外部服务，不写文件。暂不执行。",
        );
        await expect(cards).toHaveCount(previousCards + 1);
        const before = requests;
        await card().getByRole("button", { name: "取消", exact: true }).click();
        await expect(
          page.getByRole("status").filter({ hasText: "已取消本次计划操作" }),
        ).toBeVisible();
        expect(requests).toBe(before);
        await page.reload({ waitUntil: "domcontentloaded" });
        await expect(
          page.getByRole("status").filter({ hasText: "已取消本次计划操作" }),
        ).toBeVisible();
        expect(requests).toBe(before);
        await page.screenshot({
          path: join(contract.caseDir, "cancelled-plan-restored.png"),
        });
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
          review().getByRole("heading", { name: revisionTitle }),
        ).toBeVisible();
        await expect(
          review().getByText("已完成", { exact: true }),
        ).toBeVisible();
        const originalPlans = await persistedPlans();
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
        const candidate: Pick<Plan, "steps"> = JSON.parse(content.value);
        const original = originalPlans
          .filter((plan) => plan.steps.length === 2)
          .at(-1)!;
        expect(original).toBeTruthy();
        const candidateSnapshot = originalPlans.at(-1)!;
        expect(candidateSnapshot.plan_id).not.toBe(original.plan_id);
        expect(candidateSnapshot.steps.map((step) => step.id)).toEqual(
          candidate.steps.map((step) => step.id),
        );
        const newStepIds = candidate.steps
          .filter((step) => !original.steps.some((old) => old.id === step.id))
          .map((step) => step.id);
        expect(newStepIds.length).toBeGreaterThan(0);
        expect(
          candidate.steps.some(
            (step: { status?: string }) => step.status === "completed",
          ),
        ).toBe(true);
        await chat.waitForCompletion(300_000, { requireCompletionIndicator: true });
        expect(requests).toBe(before + 1);
        await expect(
          card().getByRole("button", { name: "已提交", exact: true }),
        ).toBeDisabled();
        const finalPlan = page.getByRole("region", { name: "执行计划" });
        const executed = (await persistedPlans()).at(-1)!;
        writeFileSync(
          join(contract.caseDir, "final-plan-oracle.json"),
          JSON.stringify(
            {
              conversation_id: conversationId,
              plan: executed,
            },
            null,
            2,
          ),
        );
        const lastAssistant = (await chat.persistedMessages())
          .filter((message) => message.role === "assistant")
          .at(-1)!;
        expect(Array.isArray(lastAssistant.message)).toBe(true);
        const updates = (
          lastAssistant.message as Array<{ type: string; content: unknown }>
        )
          .filter((unit) => unit.type === "plan_step_update")
          .map((unit) =>
            typeof unit.content === "string"
              ? JSON.parse(unit.content)
              : unit.content,
          );
        for (const previous of candidate.steps.filter(
          (step) => step.status === "completed" || step.status === "skipped",
        ))
          expect(updates.some((update) => update.step_id === previous.id)).toBe(
            false,
          );
        for (const step of candidate.steps.filter(
          (item) => item.status === "completed" || item.status === "skipped",
        ))
          expect(
            executed.steps.find((item) => item.id === step.id)?.status,
          ).toBe(step.status);
        for (const id of newStepIds)
          expect(executed.steps.find((item) => item.id === id)?.status).toBe(
            "completed",
          );
        await expect.poll(visibleSteps).toEqual(projectedSteps(executed));
        await expect(finalPlan.locator("li .line-through")).not.toHaveCount(0);
        await page.screenshot({
          path: join(contract.caseDir, "major-plan-executed.png"),
        });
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
