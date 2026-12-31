// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect } from "playwright/test";
import {
  mockAgentChatDiscovery,
  prepareWorkbench,
} from "../../infra/automation/d4/fixtures/workbench-controls";
import { journey } from "../../infra/automation/d4/runner/journey";

journey("CHAT-KNOWLEDGE-LABELS-D4-001", async ({ page, contract }) => {
  const base = process.env.NEXENT_BASE_URL ?? "http://localhost:3031";
  const workbenchHistories = [81, 82];
  const agentHistories = [91, 92, 93];
  const agentName = "Knowledge Analyst";
  const label = "Company Docs";
  const defaultLabel = "Company Docs 1";
  const selectedScope = {
    schema_version: 1,
    local: { mode: "override", knowledge_ids: ["21"] },
    aidp: { mode: "disabled", kds_ids: [] },
  };
  const disabledScope = {
    ...selectedScope,
    local: { mode: "disabled", knowledge_ids: [] },
  };
  const title = (id: number) => `Knowledge history ${id}`;
  const prompt = (id: number) => `Saved question ${id}`;
  const histories = [...workbenchHistories, ...agentHistories].map((id) => ({
    conversation_id: id,
    conversation_title: title(id),
    agent_id: workbenchHistories.includes(id) ? 1 : 7,
    create_time: Date.now(),
    update_time: Date.now(),
    last_activity_time: Date.now(),
    pinned_at: null,
  }));
  const state = await prepareWorkbench(page, 2, {
    longDescriptions: true,
    histories: histories.filter(({ agent_id }) => agent_id === 1),
  });
  contract.deferCleanup(async () => {
    await page.unrouteAll({ behavior: "wait" });
    await page.context().clearCookies({ name: "nexent_token_expires_at" });
  });
  await mockAgentChatDiscovery(page, [
    {
      id: "7",
      agent_id: 7,
      name: agentName,
      display_name: agentName,
      current_version_no: 3,
      is_available: true,
      is_main_agent: true,
      model_ids: [1],
      model_names: ["Fixture Model"],
      knowledge_sources: { local: true, aidp: false },
    },
  ]);
  const capabilityVersions: Array<string | null> = [];
  await page.route(
    /\/api\/agent\/7\/knowledge-capabilities(?:\?|$)/,
    (route) => {
      capabilityVersions.push(
        new URL(route.request().url()).searchParams.get("version_no"),
      );
      return route.fulfill({
        json: {
          code: 0,
          data: {
            agent_id: 7,
            version_no: 3,
            sources: {
              local: { enabled: true, default_knowledge_ids: ["22"] },
              aidp: { enabled: false, default_knowledge_ids: [] },
            },
          },
        },
      });
    },
  );
  await page.route(/\/api\/conversation\/agent_groups(?:\?|$)/, (route) =>
    route.fulfill({
      json: {
        code: 0,
        data: {
          items: [
            {
              group_key: "agent:7",
              agent_id: 7,
              agent_name: agentName,
              agent_available: true,
              last_activity_time: histories[2].last_activity_time,
            },
          ],
          pinned_items: [],
          included_items: [],
          next_cursor: null,
        },
      },
    }),
  );
  await page.route(
    /\/api\/conversation\/agent_groups\/[^/]+\/conversations/,
    (route) =>
      route.fulfill({
        json: {
          code: 0,
          data: {
            items: histories.filter(({ agent_id }) => agent_id === 7),
            pinned_items: [],
            next_cursor: null,
          },
        },
      }),
  );
  await page.route(/\/api\/conversation\/(81|82|91|92|93)(?:\?|$)/, (route) => {
    const id = Number(
      new URL(route.request().url()).pathname.split("/").at(-1),
    );
    const scope =
      id === 82 || id === 92 ? selectedScope : id === 93 ? disabledScope : null;
    const workbenchConfig = workbenchHistories.includes(id)
      ? {
          schema_version: 4,
          mode: "generic_chat",
          agent_mounts: [],
          skill_mounts: [],
          knowledge_scope: scope,
        }
      : null;
    return route.fulfill({
      json: {
        code: 0,
        data: [
          {
            ...histories.find(({ conversation_id }) => conversation_id === id),
            chat_mode: "execution",
            knowledge_scope: scope,
            workbench_config: workbenchConfig,
            workbench_config_version: workbenchConfig ? 1 : 0,
            message: [
              {
                role: "user",
                message_id: id,
                message_index: 0,
                message: prompt(id),
              },
            ],
          },
        ],
      },
    });
  });
  const knowledgeRequests: string[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (
      path.startsWith("/api/indices") ||
      path.endsWith("knowledge-capabilities") ||
      path.startsWith("/api/aidp-mgmt/")
    ) {
      knowledgeRequests.push(path);
    }
  });

  const chips = page.locator('[data-slot="composer-resources"]');
  const knowledgeButton = page.getByRole("button", {
    name: "知识库",
    exact: true,
  });
  const historyRow = (id: number) => page.getByText(title(id), { exact: true });
  const checkSelection = async (name: string | null) => {
    await expect(knowledgeButton).toBeVisible();
    if (name) {
      await expect(chips.locator("span[title]")).toHaveText([name]);
      await expect(knowledgeButton).toHaveText(/知识库\s*1/);
    } else {
      await expect(chips).toHaveCount(0);
      await expect(knowledgeButton).toHaveText("知识库");
    }
    await expect(page.getByRole("dialog")).toHaveCount(0);
  };
  const checkHistory = async (id: number, name: string | null) => {
    await expect(page.getByText(prompt(id), { exact: true })).toBeVisible();
    await checkSelection(name);
  };

  await contract.precondition(
    contract.expectedIds("preconditions")[0],
    async () => {
      await expect(
        page.getByRole("textbox", { name: "对话输入" }),
      ).toBeVisible();
      expect(state.writes).toEqual([]);
    },
  );
  await contract.step(contract.expectedIds("steps")[0], async () => {
    await page.goto(`${base}/zh/workbench?conversation_id=81`);
    await checkHistory(81, null);
    expect(knowledgeRequests).toEqual([]);
    for (const id of [82, 81, 82]) {
      await historyRow(id).click();
      await checkHistory(id, id === 82 ? label : null);
    }
  });
  await contract.step(contract.expectedIds("steps")[1], async () => {
    await page.goto(`${base}/zh/newchat?conversation_id=91`);
    await checkHistory(91, defaultLabel);
    if (!(await historyRow(92).isVisible())) {
      await page
        .getByRole("button")
        .filter({ hasText: agentName })
        .first()
        .click();
    }
    for (const [id, name] of [
      [92, label],
      [93, null],
      [91, defaultLabel],
    ] as const) {
      await historyRow(id).click();
      await checkHistory(id, name);
    }
  });
  await contract.step(contract.expectedIds("steps")[2], async () => {
    await page.goto(`${base}/zh/newchat?agent_id=7`);
    await checkSelection(defaultLabel);
    await expect(page.getByText(prompt(91), { exact: true })).toHaveCount(0);
    await chips.getByRole("button", { name: `移除 ${defaultLabel}` }).click();
    await checkSelection(null);
  });
  await contract.assertion(contract.expectedIds("assertions")[0], async () => {
    expect(knowledgeRequests).toContain("/api/indices");
    expect(new Set(knowledgeRequests)).toEqual(
      new Set(["/api/indices", "/api/agent/7/knowledge-capabilities"]),
    );
    expect(state.writes).toEqual([]);
  });
  await contract.assertion(contract.expectedIds("assertions")[1], async () => {
    await checkSelection(null);
    expect(capabilityVersions).toEqual(["3", "3"]);
    await knowledgeButton.click();
    const option = page.getByRole("dialog").getByRole("option").first();
    await expect(option).toBeVisible();
    await expect.poll(async () => (await option.boundingBox())!.height).toBeLessThan(120);
    await option.hover();
    await expect(page.getByRole("tooltip")).toContainText("Long resource description");
    await option.click();
    await expect(option).toHaveAttribute("aria-selected", "true");
    expect(state.writes).toEqual([]);
  });
});
