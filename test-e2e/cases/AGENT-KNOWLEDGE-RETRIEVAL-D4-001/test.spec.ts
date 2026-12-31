// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { journey } from "../../infra/automation/d4/runner/journey";
import {
  baseUrl,
  installEditor,
  label,
} from "../../infra/automation/d4/fixtures/agent-editor-workflows";

journey(
  "AGENT-KNOWLEDGE-RETRIEVAL-D4-001",
  async ({ page, contract, expect }) => {
    await page.setViewportSize({ width: 1920, height: 1080 });
    await page.context().addCookies([
      {
        name: "nexent_token_expires_at",
        value: String(Math.floor(Date.now() / 1000) + 3600),
        url: baseUrl,
      },
    ]);
    const fixture = await installEditor(page);
    const [knowledgeTool] = fixture.draft.tools;
    const scope = ["fixture-kb", "second-kb"];
    Object.assign(knowledgeTool, {
      source: "local",
      params: [
        { name: "index_names", type: "array", optional: true, default: scope },
        { name: "top_k", type: "number", optional: true, default: 5 },
      ],
    });
    await page.route(
      (url) => url.pathname.endsWith("/api/indices"),
      (route) =>
        route.fulfill({
          json: {
            indices: scope,
            count: scope.length,
            indices_info: scope.map((name, index) => ({
              name,
              display_name:
                index === 0
                  ? "Fixture Knowledge Base"
                  : "Second Knowledge Base",
              stats: { base_info: { doc_count: 1, chunk_count: 2 } },
            })),
          },
        }),
    );
    const initialDraft = structuredClone(fixture.draft);
    const requests: unknown[] = [];
    await page.route("**/api/tool/validate", async (route) => {
      requests.push(route.request().postDataJSON());
      await route.fulfill({
        json: JSON.stringify({
          results: [
            { title: "Fixture document", text: "The fixture retrieval hit." },
          ],
        }),
      });
    });

    const [precondition] = contract.expectedIds("preconditions");
    const [prepare, run, aidp] = contract.expectedIds("steps");
    const [localAssertion, aidpAssertion] = contract.expectedIds("assertions");
    const dialog = page.getByRole("dialog").filter({
      hasText: label("agent.knowledge.test.title"),
    });
    const runButton = dialog.getByRole("button", {
      name: label("agent.knowledge.test.run"),
    });
    await contract.precondition(precondition, async () => {
      expect((await page.request.get(baseUrl)).ok()).toBe(true);
    });
    await contract.step(prepare, async () => {
      await page.goto(`${baseUrl}/zh/agents/42`);
      await page
        .getByTestId("agent-config-card-knowledge")
        .getByRole("button", { name: label("agent.knowledge.test.title") })
        .click();
      const testColumn = dialog.locator('[data-config-part="test-column"]');
      await expect(testColumn).toHaveCSS(
        "background-color",
        "rgb(250, 250, 250)",
      );
      await expect(
        testColumn.locator('[data-config-part="test-inputs"]'),
      ).toHaveCSS("padding", "20px 24px");
      await expect(
        testColumn.locator('[data-config-part="test-result"]'),
      ).toHaveCSS("border-top-width", "1px");
      await expect(dialog.getByText("Fixture Knowledge Base")).toBeVisible();
      await expect(dialog.getByText("Second Knowledge Base")).toBeVisible();
      await expect(runButton).toBeDisabled();
      await dialog
        .getByPlaceholder(label("agent.knowledge.test.query"))
        .fill("benefits");
      await expect(runButton).toBeEnabled();
      const formMode = dialog.getByText(label("toolConfig.toolTest.form"), {
        exact: true,
      });
      const jsonMode = dialog.getByText("JSON", { exact: true });
      const setJsonScope = async (ids: string[]) => {
        await jsonMode.click();
        await dialog
          .getByRole("textbox")
          .fill(JSON.stringify({ query: "benefits", index_names: ids }));
        await formMode.click();
      };
      await setJsonScope([]);
      await expect(dialog.getByText("Fixture Knowledge Base")).toHaveCount(0);
      await expect(runButton).toBeDisabled();
      await setJsonScope(["fixture-kb"]);
      await expect(dialog.getByText("Fixture Knowledge Base")).toBeVisible();
      await expect(dialog.getByText("Second Knowledge Base")).toHaveCount(0);
      await expect(runButton).toBeEnabled();
      expect(requests).toEqual([]);
    });
    await contract.step(run, async () => {
      await runButton.click();
      await expect(dialog.getByText(/The fixture retrieval hit/)).toBeVisible();
      await expect(dialog.getByText(/Fixture document/)).toBeVisible();
      await dialog
        .locator('[data-config-part="header"]')
        .getByRole("button", { name: label("common.close") })
        .click();
      await expect(dialog).toBeHidden();
    });
    let aidpDraft: typeof initialDraft | undefined;
    await contract.step(aidp, async () => {
      expect(fixture.draft).toEqual(initialDraft);
      await page.route("**/api/tenant_config/deployment_version", (route) =>
        route.fulfill({
          json: {
            deployment_version: "speed",
            status: "success",
            enable_aidp_knowledge: true,
          },
        }),
      );
      await page.route(
        (url) => url.pathname.endsWith("/api/aidp-mgmt/knowledge-bases"),
        (route) =>
          route.fulfill({
            json: {
              total_count: 2,
              has_more: false,
              value: scope.map((id, index) => ({
                kds_id: id,
                kds_name:
                  index === 0 ? "AIDP First Library" : "AIDP Second Library",
              })),
            },
          }),
      );
      Object.assign(knowledgeTool, {
        name: "aidp_search",
        origin_name: "aidp_search",
        class_name: "AidpSearchTool",
        params: [
          { name: "kds_list", type: "array", optional: true, default: scope },
          { name: "top_k", type: "number", optional: true, default: 5 },
        ],
      });
      aidpDraft = structuredClone(fixture.draft);
      await page.reload();
      await page
        .getByTestId("agent-config-card-knowledge")
        .getByRole("button", {
          name: label("agent.knowledge.test.title"),
        })
        .click();
      await expect(dialog.getByText("AIDP First Library")).toBeVisible();
      await expect(dialog.getByText("AIDP Second Library")).toBeVisible();
      await dialog.getByText("JSON", { exact: true }).click();
      await dialog
        .getByRole("textbox")
        .fill(JSON.stringify({ query: "policy", index_names: ["second-kb"] }));
      await dialog
        .getByText(label("toolConfig.toolTest.form"), { exact: true })
        .click();
      await expect(dialog.getByText("AIDP First Library")).toHaveCount(0);
      await runButton.click();
      await expect(dialog.getByText(/The fixture retrieval hit/)).toBeVisible();
    });
    await contract.assertion(localAssertion, async () => {
      expect(requests[0]).toEqual(
        expect.objectContaining({
          name: "knowledge_base_search",
          source: "local",
          inputs: { query: "benefits", index_names: ["fixture-kb"] },
          params: { top_k: 5, index_names: scope },
        }),
      );
    });
    await contract.assertion(aidpAssertion, async () => {
      expect(requests).toHaveLength(2);
      expect(requests[1]).toEqual(
        expect.objectContaining({
          name: "aidp_search",
          source: "local",
          inputs: { query: "policy", index_names: ["second-kb"] },
          params: expect.objectContaining({ top_k: 5, index_names: scope }),
        }),
      );
      expect(fixture.draft).toEqual(aidpDraft);
      expect(fixture.updates).toEqual([]);
      expect(fixture.creationAttempts).toEqual([]);
      expect(fixture.unexpectedWrites).toEqual([]);
    });
  },
);
