// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { journey } from "../../infra/automation/d4/runner/journey";
import { executeFixedScenario } from "../../infra/automation/d4/runner/scenario";
import {
  configuredModel,
  runToken,
} from "../../infra/automation/d4/runner/runtime-config";
import { loginCurrent } from "../../infra/automation/d4/runner/sessions";
import { AgentPage } from "../../infra/automation/d4/pages/agent.page";

const caseId = "AGENT-COLLABORATOR-VERSIONS-D4-001";

journey(caseId, async (context) => {
  const { page, expect, contract } = context;
  const agents = new AgentPage(page);
  const token = runToken(caseId);
  const owned: number[] = [];
  const editors: { id: number; url: string; name: string }[] = [];
  const relationWrites: unknown[] = [];
  const collaboratorReads: string[] = [];
  // Publication refreshes the catalog independently of collaborator selection.
  let selectingCollaborators = false;
  const noticeCounts: number[] = [];
  let initialCandidates: { agent_id: number; current_version_no: number }[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (
      selectingCollaborators &&
      (path === "/api/agent/published_list" || path === "/api/agent/collaborator_candidates")
    ) {
      collaboratorReads.push(path);
    }
    if (
      request.method() !== "POST" ||
      new URL(request.url()).pathname !== "/api/agent/update"
    )
      return;
    const body = request.postDataJSON();
    if (body?.related_agents) relationWrites.push(body);
  });
  contract.deferCleanup(async () => {
    for (const id of owned.reverse()) await agents.delete(id);
  });
  const draft = () =>
    page.getByRole("dialog", { name: "添加协作智能体", exact: true });
  const notice = () =>
    draft().getByRole("button", { name: "全部更新", exact: true });

  async function closeDrawer() {
    await draft().getByRole("button", { name: "关闭", exact: true }).last().click();
    await expect(draft()).toBeHidden();
  }

  async function openEditor(url: string) {
    await page.goto(url, { waitUntil: "domcontentloaded" });
    await agents.openAdvanced();
  }

  async function openDrawer() {
    await agents.openSection("协作智能体管理");
    await page
      .getByRole("button", { name: "点击添加智能体", exact: true })
      .click();
    await expect(draft()).toBeVisible();
  }

  async function readPins(agentId: number, version: number) {
    const response = await page.request.get(
      `/api/agent/${agentId}/versions/${version}/detail`,
    );
    expect(response.ok()).toBe(true);
    const content = await response.json();
    return Object.fromEntries(
      content.sub_agent_relations.map(
        (relation: { agent_id: number; version_no: number }) => [
          relation.agent_id,
          relation.version_no,
        ],
      ),
    );
  }

  await executeFixedScenario(context, {
    preconditions: [
      async () => {
        await loginCurrent(page, "tenant_a_admin");
        for (const label of ["first", "second", "parent"]) {
          await agents.open();
          const name = `Collaborator ${label} ${token}`;
          const id = await agents.create(
            name,
            `collab_${label}_${token.replace(/[^a-z0-9_]/gi, "_")}`,
          );
          owned.push(id);
          editors.push({ id, url: page.url(), name });
          await agents.selectModel(configuredModel("llm").displayName);
          await agents.setDescription("Collaborator version acceptance");
          await agents.setPrompts({
            duty: "Preserve the configured collaborator binding.",
          });
          await agents.ensureAuthor();
        }
        return "Created three isolated editor drafts.";
      },
    ],
    steps: [
      async () => {
        const [first, second, parent] = editors;
        for (const child of [first, second]) {
          await openEditor(child.url);
          await agents.publishVersion("Initial", "");
        }
        selectingCollaborators = true;
        await openEditor(parent.url);
        expect(collaboratorReads).toEqual([]);
        const [candidates] = await Promise.all([
          page.waitForResponse(
            (response) =>
              new URL(response.url()).pathname === "/api/agent/collaborator_candidates",
          ),
          openDrawer(),
        ]);
        expect(candidates.ok()).toBe(true);
        const rows = await candidates.json();
        initialCandidates = rows;
        expect(rows).toEqual(expect.arrayContaining([
          expect.objectContaining({ agent_id: first.id, current_version_no: 1 }),
          expect.objectContaining({ agent_id: second.id, current_version_no: 1 }),
        ]));
        for (const row of rows) expect(row).not.toHaveProperty("knowledge_sources");
        expect(collaboratorReads).toEqual(["/api/agent/collaborator_candidates"]);
        await closeDrawer();
        await agents.bindInternalCollaborator(first.name);
        await agents.bindInternalCollaborator(second.name);
        await openDrawer();
        await expect(
          draft().getByRole("option", { name: first.name }),
        ).toHaveAttribute("aria-selected", "true");
        await expect(
          draft().getByRole("option", { name: second.name }),
        ).toHaveAttribute("aria-selected", "true");
        await expect(notice()).toHaveCount(0);
        noticeCounts.push(await notice().count());
        await closeDrawer();
        selectingCollaborators = false;
        await agents.publishVersion("Initial", "");
        return "The first parent release pins both initial versions.";
      },
      async () => {
        const [first, second, parent] = editors;
        for (const child of [first, second]) {
          await openEditor(child.url);
          await agents.publishVersion("Updated", "");
        }
        selectingCollaborators = true;
        await openEditor(parent.url);
        await openDrawer();
        await expect(notice()).toBeVisible();
        noticeCounts.push(await notice().count());
        await closeDrawer();
        selectingCollaborators = false;
        await agents.publishVersion("Retain pins", "");
        for (const version of [1, 2]) {
          expect(await readPins(parent.id, version)).toEqual({
            [first.id]: 1,
            [second.id]: 1,
          });
        }
        return "Both published parent versions still reference the original collaborators.";
      },
      async () => {
        const [first, second, parent] = editors;
        selectingCollaborators = true;
        await openEditor(parent.url);
        await openDrawer();
        const before = relationWrites.length;
        await notice().click();
        const firstCard = draft().getByRole("option", {
          name: first.name,
          exact: true,
        });
        await firstCard
          .getByRole("button", { name: "撤销", exact: true })
          .click();
        expect(relationWrites).toHaveLength(before);
        await expect(firstCard).toHaveAttribute("aria-selected", "true");
        const [saved] = await Promise.all([
          page.waitForResponse(
            (response) =>
              response.request().method() === "POST" &&
              response.url().includes("/api/agent/update") &&
              Boolean(
                response.request().postDataJSON()?.expected_related_agents,
              ),
          ),
          draft().getByRole("button", { name: "确认", exact: true }).click(),
        ]);
        expect(saved.ok()).toBe(true);
        expect(saved.request().postDataJSON().related_agents).toEqual(
          expect.arrayContaining([
            { agent_id: first.id, version_no: 1 },
            { agent_id: second.id, version_no: 2 },
          ]),
        );
        await expect(draft()).toBeHidden();
        selectingCollaborators = false;
        await agents.publishVersion("Second collaborator updated", "");
        expect(await readPins(parent.id, 3)).toEqual({
          [first.id]: 1,
          [second.id]: 2,
        });
        for (const version of [1, 2]) {
          expect(await readPins(parent.id, version)).toEqual({
            [first.id]: 1,
            [second.id]: 1,
          });
        }
        expect(collaboratorReads).not.toContain("/api/agent/published_list");
        return "Only the second collaborator changed after confirmation.";
      },
    ],
    assertions: [
      async () => {
        expect(noticeCounts).toEqual([0, 1]);
        return "Only changed selected versions triggered a notice.";
      },
      async () => {
        const [first, second, parent] = editors;
        expect(await readPins(parent.id, 1)).toEqual({
          [first.id]: 1,
          [second.id]: 1,
        });
        expect(await readPins(parent.id, 2)).toEqual({
          [first.id]: 1,
          [second.id]: 1,
        });
        return "Republishing alone preserved both pins.";
      },
      async () => {
        const [first, second, parent] = editors;
        expect(await readPins(parent.id, 3)).toEqual({
          [first.id]: 1,
          [second.id]: 2,
        });
        return "Only the confirmed change persisted.";
      },
      async () => {
        expect(collaboratorReads).toContain("/api/agent/collaborator_candidates");
        expect(collaboratorReads).not.toContain("/api/agent/published_list");
        for (const child of editors.slice(0, 2)) {
          expect(initialCandidates).toContainEqual(
            expect.objectContaining({ agent_id: child.id, current_version_no: 1 }),
          );
        }
        return "The drawer loaded both published versions from the candidates endpoint.";
      },
    ],
  });
});
