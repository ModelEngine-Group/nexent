// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { randomUUID } from "node:crypto";
import { existsSync, statSync } from "node:fs";
import { basename, join } from "node:path";
import { AgentPage } from "../../infra/automation/d4/pages/agent.page";
import { ChatPage } from "../../infra/automation/d4/pages/chat.page";
import {
  FixtureUnavailableError,
  journey,
} from "../../infra/automation/d4/runner/journey";
import { runToken } from "../../infra/automation/d4/runner/runtime-config";
import { executeFixedScenario } from "../../infra/automation/d4/runner/scenario";
import { loginCurrent } from "../../infra/automation/d4/runner/sessions";

const caseId = "AGENT-HOSTED-PUBLISH-D4-001";
const releasePrompt =
  "读取工作区的 release.txt，把文件中唯一的版本标识原样写入回答。";
const marker = (version: number) => `HOSTED_D4_V${version}`;

function archive(version: number): string {
  const override = process.env[`NEXENT_HOSTED_TEST_IMAGE_V${version}`];
  const home = process.env.NEXENT_TEST_HOME || process.env.TEST_ROOT;
  if (!override && !home)
    throw new FixtureUnavailableError(
      "Set NEXENT_TEST_HOME to the prepared test home.",
    );
  const path =
    override || join(home!, "assets", "d4", "hosted-agents", `v${version}.tar`);
  if (
    !existsSync(path) ||
    !statSync(path).isFile() ||
    statSync(path).size === 0
  ) {
    throw new FixtureUnavailableError(
      `Supply a hosted v1 Docker archive with /opt/agent/seed/release.txt containing ${marker(version)} in assets/d4/hosted-agents/v${version}.tar or NEXENT_HOSTED_TEST_IMAGE_V${version}.`,
    );
  }
  return path;
}

journey(caseId, async (context) => {
  const { page, expect, contract } = context;
  const missingEmbedding = page.getByRole("dialog", {
    name: "尚未配置向量模型",
  });
  await page.addLocatorHandler(missingEmbedding, async () => {
    await missingEmbedding
      .getByRole("button", { name: "关闭", exact: true })
      .click();
  });
  const agents = new AgentPage(page);
  const chat = new ChatPage(page);
  const display = "Hosted " + runToken(caseId);
  const memory = "memo-" + randomUUID().slice(0, 12);
  const images = new Map<number, string>();
  const conversations = new Set<number>();
  const sent: number[] = [];
  let id = 0;
  let editor = "";
  let firstChat = 0;
  let firstTitle = "";
  let beforePublish: number | undefined;
  // Read receipts in the actual browser origin, including its scoped login cookies.
  async function browserRequest(
    url: string,
    method = "GET",
    data?: Record<string, unknown>,
    key?: string,
  ) {
    const response = await page.evaluate(
      async ({ url, method, data, key }) => {
        const r = await fetch(url, {
          method,
          credentials: "same-origin",
          headers: {
            ...(data ? { "Content-Type": "application/json" } : {}),
            ...(key ? { "Idempotency-Key": key } : {}),
          },
          body: data ? JSON.stringify(data) : undefined,
        });
        return { status: r.status, payload: await r.json().catch(() => null) };
      },
      { url, method, data, key },
    );
    return {
      ok: () => response.status >= 200 && response.status < 300,
      status: () => response.status,
      json: async () => response.payload,
    };
  }
  const versionGroup = (version: number) =>
    page.getByRole("group", { name: `v${version}`, exact: true });
  const configUrl = () => `/api/agent/${id}/hosted_config`;
  const deploymentsUrl = () => `/api/agent/${id}/hosted_deployments`;
  const operationsUrl = () => `/api/agent/${id}/hosted_operations`;
  page.on("request", (req) => {
    if (
      id &&
      req.method() === "POST" &&
      new URL(req.url()).pathname.endsWith("/api/agent/run")
    ) {
      const body = req.postDataJSON();
      if (body?.query) sent.push(Number(body.agent_id));
    }
  });
  async function upload(version: number) {
    const image = images.get(version)!;
    await page
      .locator('input[type="file"][accept=".tar"]')
      .setInputFiles(image);
    await expect(page.getByText(basename(image), { exact: true })).toBeVisible({
      timeout: 180_000,
    });
    const save = page.getByRole("button", { name: /^保\s*存$/ });
    const saved = page.waitForResponse(
      (r) =>
        r.request().method() === "PUT" &&
        new URL(r.url()).pathname.endsWith(configUrl()),
    );
    await save.click();
    const response = await saved;
    expect(response.ok()).toBe(true);
    const body = await response.json();
    expect(body.artifact.architecture).toBeTruthy();
    expect(body.artifact.image_id).toMatch(/^sha256:[a-f\d]{64}$/i);
    await expect(save).toBeDisabled();
  }
  async function publish(version: number) {
    await page
      .getByRole("textbox", { name: "版本名称（可选）" })
      .fill("D4 v" + version);
    await page.getByRole("button", { name: "发布版本", exact: true }).click();
    await expect(versionGroup(version)).toContainText("当前版本", {
      timeout: 180_000,
    });
    await expect(versionGroup(version)).toContainText("就绪");
    await expect(
      versionGroup(version).getByRole("table").getByText("可用", { exact: true }),
    ).toBeVisible({ timeout: 120_000 });
  }
  async function ask(prompt: string, token: string) {
    const answer = await chat.startMessage(prompt);
    const conversation = chat.currentConversationId();
    expect(conversation).toBeGreaterThan(0);
    conversations.add(conversation);
    await chat.waitForCompletion(120_000);
    await expect(answer).toContainText(token);
    return conversation;
  }

  contract.deferCleanup(async () => {
    if (!id) return;
    const failures: string[] = [];
    try {
      const deployments = await browserRequest(deploymentsUrl());
      if (!deployments.ok()) throw new Error("Cannot list owned deployments");
      const { items } = await deployments.json();
      for (const item of items) {
        if (item.status === "stopped") continue;
        const config = await browserRequest(configUrl());
        if (!config.ok()) throw new Error("Cannot load owned draft");
        const { draft_revision } = await config.json();
        const stop = await browserRequest(
          operationsUrl(),
          "POST",
          {
            action: "stop",
            draft_revision,
            target_version_no: item.version_no,
          },
          randomUUID(),
        );
        if (!stop.ok())
          throw new Error(
            "Could not stop owned deployment v" + item.version_no,
          );
        const { operation_id } = await stop.json();
        await expect
          .poll(
            async () => {
              const op = await browserRequest(
                operationsUrl() + "/" + operation_id,
              );
              expect(op.ok()).toBe(true);
              return (await op.json()).status;
            },
            { timeout: 120_000 },
          )
          .toBe("succeeded");
      }
    } catch (e) {
      failures.push(String(e));
    }
    for (const conversation of conversations) {
      try {
        const deleted = await browserRequest(
          "/api/conversation/" + conversation,
          "DELETE",
        );
        if (!deleted.ok())
          throw new Error("Could not clean up owned conversation");
      } catch (e) {
        failures.push(String(e));
      }
    }
    try {
      const remove = await browserRequest("/api/agent", "DELETE", {
        agent_id: id,
      });
      expect(remove.ok()).toBe(true);
      const deleted = await browserRequest(configUrl());
      expect([403, 404]).toContain(deleted.status());
    } catch (e) {
      failures.push(String(e));
    }
    if (failures.length)
      throw new Error("Hosted resource cleanup failed: " + failures.join(", "));
  });

  await executeFixedScenario(context, {
    preconditions: [
      async () => {
        images.set(1, archive(1));
        images.set(2, archive(2));
        await loginCurrent(page, "tenant_a_admin");
        await agents.open();
        const capability = await browserRequest(
          "/api/tenant_config/hosted_capability",
        );
        if (
          !capability.ok() ||
          !(await capability.json()).hosted_agents_enabled
        ) {
          throw new FixtureUnavailableError(
            "Enable hosted publishing for the configured D4 tenant and provision its dedicated Docker worker and model connection.",
          );
        }
        return "Publisher session, dedicated worker capability and two prepared archives available.";
      },
    ],
    steps: [
      async () => {
        await agents.createButton().click();
        const modal = page.getByRole("dialog", { name: "创建智能体" });
        await modal.getByRole("radio", { name: "托管镜像 Agent" }).check();
        await modal.getByRole("textbox", { name: /智能体名称/ }).fill(display);
        const created = page.waitForResponse(
          (r) =>
            r.request().method() === "POST" &&
            new URL(r.url()).pathname.endsWith("/api/agent/hosted_drafts"),
        );
        await modal.getByRole("button", { name: "创建", exact: true }).click();
        const response = await created;
        expect(response.ok()).toBe(true);
        id = Number((await response.json()).agent_id);
        expect(id).toBeGreaterThan(0);
        await expect(
          page.getByRole("heading", { name: display, exact: true }),
        ).toBeVisible();
        editor = page.url();
        await upload(1);
        await page
          .getByRole("textbox", { name: "测试问题" })
          .fill(releasePrompt);
        await page.getByRole("button", { name: "运行测试" }).click();
        await expect(page.getByRole("log")).toContainText(marker(1), {
          timeout: 150_000,
        });
        const config = await browserRequest(configUrl());
        expect(config.ok()).toBe(true);
        beforePublish = (await config.json()).current_version_no;
        expect(beforePublish).toBe(0);
        await expect(page.getByText("尚无已发布的版本")).toBeVisible();
        return "Uploaded a validated archive and observed its release marker in the draft test, with no active version.";
      },
      async () => {
        await publish(1);
        await page.reload();
        await expect(versionGroup(1)).toContainText("就绪");
        await chat.openAgent(display);
        firstChat = await ask(
          `记住口令 ${memory}。本轮仅需执行以下任务：${releasePrompt}`,
          marker(1),
        );
        const followup = await ask("仅回复上一轮用户给出的口令。", memory);
        expect(followup).toBe(firstChat);
        firstTitle = await chat.persistedThreadTitle(firstChat);
        return "Opened the published entry and received the v1 file marker and a subsequent answer recalling the conversation's unique token.";
      },
      async () => {
        await page.goto(editor);
        await upload(2);
        await publish(2);
        await chat.openAgent(display);
        if (await chat.userMessages().count())
          await chat.newConversation(display);
        const updated = await ask(releasePrompt, marker(2));
        expect(updated).not.toBe(firstChat);
        await page.goto(editor);
        await versionGroup(1)
          .getByRole("button", { name: "回滚到此版本" })
          .click();
        await page
          .getByRole("dialog")
          .getByRole("button", { name: /确\s*(认|定)/ })
          .click();
        await expect(versionGroup(1)).toContainText("当前版本", {
          timeout: 180_000,
        });
        await expect(versionGroup(2)).not.toContainText("当前版本");
        await chat.openAgent(display);
        if (await chat.userMessages().count())
          await chat.newConversation(display);
        const rolledBack = await ask(releasePrompt, marker(1));
        expect(rolledBack).not.toBe(updated);
        expect(rolledBack).not.toBe(firstChat);
        const chatUrl = page.url();
        await page.goto(editor);
        await versionGroup(2).getByRole("button", { name: "停止部署" }).click();
        await page
          .getByRole("dialog")
          .getByRole("button", { name: /确\s*(认|定)/ })
          .click();
        await expect(
          versionGroup(2).getByRole("table").getByText("已停止", { exact: true }),
        ).toBeVisible({ timeout: 120_000 });
        await page.goto(chatUrl);
        await chat.openThread(firstTitle);
        await expect(
          chat.assistantMessages().filter({ hasText: marker(1) }),
        ).toBeVisible();
        await expect(
          chat.assistantMessages().filter({ hasText: memory }).last(),
        ).toBeVisible();
        await page
          .getByRole("button", { name: "归档对话", exact: true })
          .click();
        const archived = page.waitForResponse(
          (response) =>
            response.request().method() === "POST" &&
            new URL(response.url()).pathname.endsWith(
              "/hosted_sessions/" + firstChat + "/archive",
            ),
        );
        await page
          .getByRole("dialog", { name: "归档对话" })
          .getByRole("button", { name: /确\s*(认|定)/ })
          .click();
        expect((await archived).ok()).toBe(true);
        await page.reload();
        await chat.openThread(firstTitle);
        await expect(
          page
            .getByText("该对话已归档，可继续查看历史消息。", { exact: true })
            .first(),
        ).toBeVisible();
        await expect(
          chat.assistantMessages().filter({ hasText: memory }).last(),
        ).toBeVisible();
        await expect(
          page.getByRole("button", { name: "发送", exact: true }),
        ).toBeDisabled();
        await expect(
          page.getByRole("button", { name: "归档对话", exact: true }),
        ).toHaveCount(0);
        return "Published v2, verified its execution, restored v1 for a new session, and archived the old conversation with its messages readable after reload and sending disabled.";
      },
    ],
    assertions: [
      async () => {
        expect(beforePublish).toBe(0);
        return "Interactive test produced output with no active release.";
      },
      async () => {
        expect(firstChat).toBeGreaterThan(0);
        expect(conversations.size).toBe(3);
        return "Two related prompts shared the first persisted conversation; subsequent new-version conversations were distinct.";
      },
      async () => {
        expect(sent).toEqual([id, id, id, id]);
        await expect(chat.assistantMessages()).toHaveCount(2);
        return "Rollback and history view generated no extra runs and historical turns remained available.";
      },
    ],
  });
});
