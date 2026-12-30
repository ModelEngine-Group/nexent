// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { journey } from "../../infra/automation/d4/runner/journey";
import { executeFixedScenario } from "../../infra/automation/d4/runner/scenario";
import { configuredModel, runToken } from "../../infra/automation/d4/runner/runtime-config";
import { loginCurrent } from "../../infra/automation/d4/runner/sessions";
import { AgentPage } from "../../infra/automation/d4/pages/agent.page";

journey("PW-AGENT-COPY-01", async (context) => {
  const { page, expect, contract } = context;
  const token = runToken("PW-AGENT-COPY-01");
  const safeToken = token.replace(/[^a-z0-9_]/gi, "_");
  const sourceDisplay = `D4 Copy Source ${token}`;
  const sourceVariable = `d4_copy_source_${safeToken}`;
  const firstCopyDisplay = `${sourceDisplay}副本`;
  const secondCopyDisplay = `${firstCopyDisplay}_1`;
  const guide = {
    greeting_message: `欢迎使用智能体 ${token}！`,
    example_questions: [`我能用 ${token} 做什么？`, `如何开始使用 ${token}？`],
  };
  const agents = new AgentPage(page);
  let modelName = "";
  let sourceId = 0;
  let firstCopyId = 0;
  let secondCopyId = 0;

  const readDraft = async (agentId: number) => {
    const response = await page.request.post("/api/agent/search_info", {
      data: { agent_id: agentId, version_no: 0 },
    });
    expect(response.ok()).toBe(true);
    const body = await response.json();
    const { agent_id, name, display_name, greeting_message, example_questions } = body?.data ?? body;
    expect(agent_id).toBe(agentId);
    return { agent_id, name, display_name, greeting_message, example_questions };
  };
  let drafts: Awaited<ReturnType<typeof readDraft>>[] = [];

  contract.deferCleanup(async () => { if (sourceId > 0) await agents.delete(sourceId); });
  contract.deferCleanup(async () => { if (firstCopyId > 0) await agents.delete(firstCopyId); });
  contract.deferCleanup(async () => { if (secondCopyId > 0) await agents.delete(secondCopyId); });

  await executeFixedScenario(context, {
    preconditions: [
      async () => {
        modelName = configuredModel("llm").displayName;
        await loginCurrent(page, "tenant_a_admin");
        await agents.open();
        return `tenant administrator opened Agent management with LLM ${modelName} configured`;
      },
      async () => {
        sourceId = await agents.create(sourceDisplay, sourceVariable);
        await agents.selectModel(modelName);
        return `created run-scoped source Agent ${sourceDisplay} with model ${modelName}`;
      },
    ],
    steps: [
      async () => {
        await agents.setConversationGuide(guide.greeting_message, guide.example_questions[0]);
        await page.getByRole("button", { name: /添加(示例)?问题/ }).click();
        const secondQuestion = page.getByPlaceholder("请输入示例问题").nth(1);
        await secondQuestion.fill(guide.example_questions[1]);
        await secondQuestion.blur();
        // Wait for the exact saved draft before leaving the editor for the copy menu.
        await expect.poll(() => readDraft(sourceId), { timeout: 30_000 }).toMatchObject(guide);
        await agents.expectAgentAvailable(sourceDisplay);
        return `source draft ${sourceId} persisted its greeting and two ordered questions`;
      },
      async () => {
        firstCopyId = await agents.copyAgent(sourceDisplay);
        await agents.expectAgentAvailable(firstCopyDisplay);
        return `first copy created as ${firstCopyDisplay} (id=${firstCopyId}) and stayed available`;
      },
      async () => {
        const listed = await page.request.get("/api/agent/list");
        expect(listed.ok()).toBe(true);
        const payload = await listed.json();
        // /api/agent/list returns a bare JSON array, not a wrapped object.
        const rows = Array.isArray(payload) ? payload : (Array.isArray(payload?.data) ? payload.data : []);
        const first = rows.find((row: { display_name?: string }) => row.display_name === firstCopyDisplay);
        expect(first).toBeTruthy();
        expect(first?.agent_id).toBe(firstCopyId);
        expect(first?.name).toBe(`${sourceVariable}_copy`);
        return `first copy identifiers resolved to unique values (name=${first?.name}, display_name=${first?.display_name})`;
      },
      async () => {
        secondCopyId = await agents.copyAgent(sourceDisplay);
        await agents.expectAgentAvailable(secondCopyDisplay);
        const listed = await page.request.get("/api/agent/list");
        expect(listed.ok()).toBe(true);
        const payload = await listed.json();
        // /api/agent/list returns a bare JSON array, not a wrapped object.
        const rows = Array.isArray(payload) ? payload : (Array.isArray(payload?.data) ? payload.data : []);
        const names = rows.filter(
          (row: { display_name?: string }) =>
            row.display_name === sourceDisplay ||
            row.display_name === firstCopyDisplay ||
            row.display_name === secondCopyDisplay,
        );
        expect(names).toHaveLength(3);
        const identifiers = new Set(names.map((row: { name?: string; display_name?: string }) => `${row.name}|${row.display_name}`));
        expect(identifiers.size).toBe(3);
        expect(names).toContainEqual(expect.objectContaining({
          agent_id: secondCopyId, name: `${sourceVariable}_copy_1`, display_name: secondCopyDisplay,
        }));
        return "source and both copies coexist with pairwise-unique name/display_name pairs";
      },
      async () => {
        await agents.expectAgentAvailable(firstCopyDisplay);
        await agents.expectAgentAvailable(secondCopyDisplay);
        drafts = await Promise.all([sourceId, firstCopyId, secondCopyId].map(readDraft));
        expect(drafts[0].name).toBe(sourceVariable);
        expect(drafts[0].display_name).toBe(sourceDisplay);
        return "both copies were available and all three drafts were retrieved by ID";
      },
    ],
    assertions: [
      async () => {
        expect(firstCopyId).toBeGreaterThan(0);
        expect(secondCopyId).toBeGreaterThan(0);
        expect(new Set([sourceId, firstCopyId, secondCopyId]).size).toBe(3);
        return "two distinct copies were created through the Agent card menu";
      },
      async () => {
        const listed = await page.request.get("/api/agent/list");
        expect(listed.ok()).toBe(true);
        const payload = await listed.json();
        // /api/agent/list returns a bare JSON array, not a wrapped object.
        const rows = Array.isArray(payload) ? payload : (Array.isArray(payload?.data) ? payload.data : []);
        const copies = rows.filter(
          (row: { display_name?: string }) =>
            row.display_name === firstCopyDisplay || row.display_name === secondCopyDisplay,
        );
        expect(copies).toHaveLength(2);
        for (const copy of copies) {
          expect(copy.is_available).not.toBe(false);
          expect(copy.unavailable_reasons || []).not.toContain("duplicate_name");
          expect(copy.unavailable_reasons || []).not.toContain("duplicate_display_name");
        }
        return "both copies stayed available without duplicate unavailable reasons";
      },
      async () => {
        await agents.expectAgentAvailable(firstCopyDisplay);
        await agents.expectAgentAvailable(secondCopyDisplay);
        return "copies remained publishable candidates after the copy journey";
      },
      async () => {
        expect(drafts).toHaveLength(3);
        for (const draft of drafts) {
          expect(draft.greeting_message, `Agent ${draft.agent_id} greeting`).toBe(guide.greeting_message);
          expect(draft.example_questions, `Agent ${draft.agent_id} ordered questions`).toEqual(guide.example_questions);
        }
        return "the original and both copied drafts retained the saved greeting and both questions in order";
      },
    ],
  });
});
