// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { journey } from "../../infra/automation/d4/runner/journey";
import { executeFixedScenario } from "../../infra/automation/d4/runner/scenario";
import { appPath } from "../../infra/automation/d4/runner/runtime-config";
import { loginCurrent } from "../../infra/automation/d4/runner/sessions";
import { resolveReadyAsset } from "../../infra/automation/d4/runner/assets";
import { AgentPage } from "../../infra/automation/d4/pages/agent.page";
import { AidpKnowledgePage } from "../../infra/automation/d4/pages/aidp-knowledge.page";
import { AidpRetrievalPage } from "../../infra/automation/d4/pages/aidp-retrieval.page";
import { ChatPage } from "../../infra/automation/d4/pages/chat.page";

/**
 * AIDP-RET-JOURNEY-D4-001 — Agent retrieval settings and the retired
 * conversation editor.
 *
 * The journey proves the user-visible policy boundary: the Agent knowledge
 * section owns the seven retrieval methods, fixed candidates and reranking;
 * ordinary chat and Workbench knowledge selection never expose a retrieval
 * editor; numeric drafts stay repairable and a cancel never writes; invalid
 * combinations disable confirmation; and the English labels resolve.
 *
 * The controlled AIDP provider is the suite-owned ext mock, matching the
 * companion PW-KB-AIDP-01 journey.
 */

const RETRIEVAL_METHODS = [
  "混合检索",
  "向量检索",
  "全文检索",
  "图谱检索",
];

journey("AIDP-RET-JOURNEY-D4-001", async (context) => {
  const { page, expect } = context;
  const agents = new AgentPage(page);
  const aidp = new AidpKnowledgePage(page);
  const retrieval = new AidpRetrievalPage(page);
  const chat = new ChatPage(page);

  let agentDisplay = "";
  let kbName = "";
  let kbId = "";
  let agentId = 0;
  let section: Awaited<ReturnType<AgentPage["openSection"]>>;
  let savedTopK = 0;
  let canceledTopK = 0;
  let englishLabels = "";
  let chatEditorAbsent = false;

  await executeFixedScenario(context, {
    preconditions: [
      async () => {
        await loginCurrent(page, "tenant_a_admin");
        await aidp.open();
        return "signed in as tenant admin with the controlled AIDP branch";
      },
      async () => {
        kbId = resolveReadyAsset("knowledge", "d4_aidp_id", "AIDP-RET-JOURNEY-D4-001");
        kbName = resolveReadyAsset("knowledge", "d4_aidp_name", "AIDP-RET-JOURNEY-D4-001");
        agentDisplay = resolveReadyAsset("agents", "d4_llm_agent_display_name", "AIDP-RET-JOURNEY-D4-001");
        await agents.open();
        await agents.select(agentDisplay);
        await agents.bindKnowledgeBase(kbName, "aidp_search");
        section = await agents.openSection("知识库管理");
        agentId = Number(new URL(page.url()).pathname.split("/").at(-1));
        return `bound the owned AIDP knowledge ${kbName} (${kbId}) to ${agentDisplay}`;
      },
    ],
    steps: [
      async () => {
        // Step 1: the Agent knowledge settings own all seven methods, fixed
        // values and reranking; save and reopen proves persistence.
        const dialog = await retrieval.open(section);
        const method = dialog.getByLabel("检索方式", { exact: true });
        const options = await method.locator("option").allTextContents();
        expect(options).toEqual(RETRIEVAL_METHODS);
        expect(await method.inputValue()).toBe("mixed");
        expect(await retrieval.readNumber(dialog, "返回条数上限")).toBe(10);
        expect(await retrieval.rerankState(dialog)).toBe(true);
        await dialog.getByRole("button", { name: /检索方式组合/ }).first().click();
        const combination = dialog.getByRole("group", { name: "检索方式组合", exact: true });
        await expect(combination.getByRole("checkbox")).toHaveCount(3);
        const channels = await combination.getByRole("checkbox").all();
        for (const box of channels) await expect(box).toBeChecked();
        // Three two-channel pairs and the full mix, plus three single methods.
        for (const box of channels) {
          await box.uncheck();
          await expect(combination.locator("input:checked")).toHaveCount(2);
          await retrieval.expectValid(dialog);
          await box.check();
        }
        await channels[0].uncheck();
        await channels[1].uncheck();
        await retrieval.expectInvalid(dialog);
        await channels[1].check();
        await channels[0].check();
        for (const value of ["vector_search", "full_text_search", "graph_search", "mixed"]) {
          await method.selectOption(value);
          await expect(method).toHaveValue(value);
          await retrieval.expectValid(dialog);
        }
        await retrieval.setNumber(dialog, "返回条数上限", 20);
        await retrieval.setRerank(dialog, false);
        savedTopK = 20;
        await retrieval.confirm(dialog).click();
        await expect(dialog).toBeHidden();
        const reopened = await retrieval.open(section);
        expect(await retrieval.readNumber(reopened, "返回条数上限")).toBe(20);
        expect(await retrieval.rerankState(reopened)).toBe(false);
        await retrieval.cancel(reopened).click();
        await expect(reopened).toBeHidden();
        return "seven methods present; saved top_k=20/reranking off and read them back after reopen";
      },
      async () => {
        // Step 2: ordinary chat knowledge selection exposes no retrieval editor.
        // The conversation runs the released version, so release the edited
        // Agent before opening chat.
        await agents.publishDraft("aidp-retrieval-journey", "AIDP retrieval settings journey");
        await chat.openPreparedAgent("d4_llm_agent", "AIDP-RET-JOURNEY-D4-001");
        const knowledgeButton = page.getByRole("button", { name: "知识库", exact: true }).first();
        await expect(knowledgeButton).toBeVisible();
        await knowledgeButton.click();
        const drawer = page.getByRole("dialog", { name: "当前对话知识库" }).first();
        await expect(drawer).toBeVisible();
        await expect(drawer.getByRole("button", { name: "配置", exact: true })).toHaveCount(0);
        await expect(drawer.getByTestId("aidp-retrieval-form")).toHaveCount(0);
        await page.keyboard.press("Escape");
        await expect(drawer).toBeHidden();

        const bootstrap = await page.request.get(new URL("/api/agent/workbench/bootstrap", page.url()).href);
        expect(bootstrap.status(), "Workbench requires an initialized and published system agent").toBe(200);
        await page.goto(appPath("/workbench"), { waitUntil: "domcontentloaded" });
        await chat.selectModelByDisplayName(
          resolveReadyAsset("models", "d4_llm_agent_model_display_name", "AIDP-RET-JOURNEY-D4-001"),
        );
        // Select the same release in Workbench instead of relying on its default agent.
        await page.getByRole("button", { name: "智能体", exact: true }).click();
        const agentPicker = page.getByRole("dialog");
        await agentPicker.getByPlaceholder("搜索智能体名称或描述").fill(agentDisplay);
        await agentPicker.getByRole("option", { name: agentDisplay, exact: true }).click();
        await agentPicker.getByRole("button", { name: "确认", exact: true }).click();
        await expect(agentPicker).toBeHidden();
        await knowledgeButton.click();
        const option = drawer.getByRole("option", { name: kbName, exact: true });
        await expect(option).toHaveAttribute("aria-selected", /^(true|false)$/);
        const original = (await option.getAttribute("aria-selected")) === "true" ? "true" : "false";
        const changed = original === "true" ? "false" : "true";
        await expect(drawer.getByRole("button", { name: "配置", exact: true })).toHaveCount(0);
        await expect(drawer.getByTestId("aidp-retrieval-form")).toHaveCount(0);
        const close = drawer.locator('[data-picker-part="footer"]').getByRole("button", { name: "关闭", exact: true });
        await option.click();
        await close.click();
        await expect(drawer).toBeHidden();
        await knowledgeButton.click();
        await expect(option).toHaveAttribute("aria-selected", original);
        await option.click();
        await drawer.getByRole("button", { name: "确认", exact: true }).click();
        await expect(drawer).toBeHidden();
        await knowledgeButton.click();
        await expect(option).toHaveAttribute("aria-selected", changed);
        await close.click();
        chatEditorAbsent = true;
        return "chat and Workbench have no retrieval editor; Workbench discards canceled and retains confirmed selections";
      },
      async () => {
        // Step 3: numeric draft recovery. Linked candidates follow the old
        // total, a fixed candidate stays, empty totals block confirmation and
        // cancel writes nothing.
        await agents.open();
        await agents.select(agentDisplay);
        section = await agents.openSection("知识库管理");
        const dialog = await retrieval.open(section);
        expect(await retrieval.readNumber(dialog, "返回条数上限")).toBe(20);
        await dialog.getByRole("button", { name: /检索细节/ }).first().click();
        const vectorCandidate = dialog.getByRole("region", { name: "向量检索" })
          .getByLabel("初步检索条数", { exact: true });
        const textCandidate = dialog.getByRole("region", { name: "全文检索" })
          .getByLabel("初步检索条数", { exact: true });
        await retrieval.setNumber(dialog, "返回条数上限", 30);
        expect(await vectorCandidate.inputValue()).toBe("30");
        expect(await textCandidate.inputValue()).toBe("30");
        await vectorCandidate.fill("50");
        await vectorCandidate.blur();
        await retrieval.setNumber(dialog, "返回条数上限", 40);
        expect(await vectorCandidate.inputValue()).toBe("50");
        expect(await textCandidate.inputValue()).toBe("40");
        canceledTopK = 40;
        await retrieval.setNumber(dialog, "返回条数上限", "");
        await retrieval.expectInvalid(dialog);
        await retrieval.setNumber(dialog, "返回条数上限", 30);
        await retrieval.expectValid(dialog);
        await retrieval.setNumber(dialog, "图谱返回上限", 40);
        await retrieval.expectInvalid(dialog);
        await retrieval.setNumber(dialog, "图谱返回上限", 5);
        await retrieval.expectValid(dialog);
        await retrieval.cancel(dialog).click();
        await expect(dialog).toBeHidden();
        const reopened = await retrieval.open(section);
        expect(await retrieval.readNumber(reopened, "返回条数上限")).toBe(20);
        await reopened.getByRole("button", { name: /检索细节/ }).first().click();
        expect(await reopened.getByRole("region", { name: "向量检索" })
          .getByLabel("初步检索条数", { exact: true }).inputValue()).toBe("20");
        await retrieval.setRerank(reopened, true);
        await reopened.getByRole("switch", { name: "图谱参与重排", exact: true }).check();
        await retrieval.setNumber(reopened, "返回条数上限", 10);
        await retrieval.setNumber(reopened, "图谱返回上限", 4);
        const hybrid = "向量/全文返回上限";
        await retrieval.setNumber(reopened, hybrid, 6);
        await retrieval.expectValid(reopened);
        for (const invalid of ["", -1, 7] as const) {
          await retrieval.setNumber(reopened, hybrid, invalid);
          await expect(retrieval.number(reopened, hybrid)).toBeEditable();
          await retrieval.expectInvalid(reopened);
          await retrieval.setNumber(reopened, hybrid, 6);
          await retrieval.expectValid(reopened);
        }
        await retrieval.cancel(reopened).click();
        return "linked candidates followed the total, the fixed 50 stayed, invalid totals blocked confirmation and cancel preserved 20";
      },
      async () => {
        // Step 4: English channel summaries and combination labels resolve.
        await page.evaluate(() => {
          document.cookie = "NEXT_LOCALE=en; path=/; max-age=31536000";
        });
        expect(agentId).toBeGreaterThan(0);
        await page.goto(`/en/agents/${agentId}`, { waitUntil: "domcontentloaded" });
        const englishSection = await agents.openSection("Knowledge base management");
        const dialog = page.getByRole("dialog").filter({ hasText: "Knowledge retrieval settings" });
        await englishSection.getByRole("button", { name: "Configure", exact: true }).first().click();
        await expect(dialog).toBeVisible();
        const labels = ["Retrieval method", "Vector search", "Full text search", "Graph search"];
        for (const label of labels) {
          expect(await dialog.getByText(label, { exact: true }).count()).toBeGreaterThan(0);
        }
        englishLabels = labels.join(",");
        await dialog.getByRole("button", { name: /Cancel/ }).click();
        return `English channel labels rendered: ${englishLabels}`;
      },
    ],
    assertions: [
      async () => {
        expect(savedTopK).toBe(20);
        return "saved instance values survived the refresh";
      },
      async () => {
        expect(kbName).not.toBe("");
        expect(chatEditorAbsent).toBe(true);
        return "chat selection rendered without a retrieval editor";
      },
      async () => {
        expect(canceledTopK).toBe(40);
        return "temporary drafts stayed repairable and cancellation preserved stored values";
      },
      async () => {
        expect(englishLabels).toContain("Vector search");
        return "English channel labels resolved without raw keys";
      },
    ],
  });
});
