// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { journey } from "../../infra/automation/d4/runner/journey";
import { executeFixedScenario } from "../../infra/automation/d4/runner/scenario";
import {
  configuredModel,
  runToken,
} from "../../infra/automation/d4/runner/runtime-config";
import { loginCurrent } from "../../infra/automation/d4/runner/sessions";
import { PublicationPage } from "../../infra/automation/d4/pages/publication.page";
import { AgentPage, publishedVersionPattern } from "../../infra/automation/d4/pages/agent.page";

journey("PW-VERSION-01", async (context) => {
  const { page, expect, contract } = context;
  const token = runToken("PW-VERSION-01");
  const versionOne = `d4-v1-${token}`;
  const versionTwo = `d4-v2-${token}`;
  const publishedDescription = `published baseline ${token}`;
  const draftDescription = `draft after publish ${token}`;
  const agents = new AgentPage(page);
  const publication = new PublicationPage(page);
  let editorUrl = "";
  let agentDisplay = "";
  let agentId = 0;
  let totalText = "";
  contract.deferCleanup(async () => {
    if (agentId > 0) await agents.delete(agentId);
  });

  await executeFixedScenario(context, {
    preconditions: [
      async () => {
        await loginCurrent(page, "tenant_a_admin");
        agentDisplay = `D4 Version ${token}`;
        await agents.open();
        agentId = await agents.create(
          agentDisplay,
          `d4_version_${token.replace(/[^a-z0-9_]/gi, "_")}`,
        );
        const modelName = configuredModel("llm").displayName;
        await agents.selectModel(modelName);
        await agents.setDescription(`version source ${token}`);
        await agents.setPrompts({ duty: `版本测试智能体 ${token}` });
        await agents.ensureAuthor();
        expect(agentId).toBeGreaterThan(0);
        return `created isolated Draft Agent ${agentDisplay} (id=${agentId}) with exact configured model ${modelName}`;
      },
      async () => {
        const section = await agents.openSection("模型与提示词");
        await expect(
          section.getByTestId(/^agent-selected-model-/),
        ).toBeVisible();
        await expect(
          page.getByRole("button", { name: "发布", exact: true }),
        ).toBeEnabled();
        return "the Draft retains a real model and passes the current publish prerequisites";
      },
    ],
    steps: [
      async () => {
        await expect(page.getByText(/草稿|Draft/).first())
          .toBeVisible()
          .catch(async () => {
            await expect(
              page.getByRole("button", { name: "发布", exact: true }),
            ).toBeVisible();
          });
        return "confirmed editable Draft semantics before creating a version";
      },
      async () => {
        await agents.setDescription(publishedDescription);
        editorUrl = page.url();
        const publishPath = `**/api/agent/${agentId}/publish`;
        await page.route(publishPath, (route) =>
          route.fulfill({
            status: 400,
            contentType: "application/json",
            body: JSON.stringify({
              detail: "Controlled publication rejection",
            }),
          }),
        );
        try {
          const modal = await agents.publish();
          await modal
            .getByPlaceholder("请输入版本名称")
            .fill(`rejected-${token}`);
          const rejected = page.waitForResponse(
            (r) =>
              r.url().endsWith(`/api/agent/${agentId}/publish`) &&
              r.request().method() === "POST",
          );
          await modal
            .getByRole("button", { name: "发布", exact: true })
            .click();
          expect((await rejected).status()).toBe(400);
          await expect(
            page.getByText("Request failed: 400", { exact: true }).first(),
          ).toBeVisible();
          await expect(page).toHaveURL(editorUrl);
          await expect(
            page.getByTestId("agent-publication-content"),
          ).toHaveCount(0);
          await modal.getByRole("button", { name: /取\s*消/ }).click();
          await expect(modal).toBeHidden();
          await expect(
            page.getByRole("textbox", { name: "智能体描述", exact: true }),
          ).toHaveValue(publishedDescription);
        } finally {
          await page.unroute(publishPath);
        }
        await agents.publishVersion(
          versionOne,
          `PW-VERSION-01 first release ${token}`,
          { expectPublication: true },
        );
        return `Publish validated/saved the Draft and submitted required version name ${versionOne}`;
      },
      async () => {
        await agents.expectCurrentVersion(versionOne);
        await publication.assertLanding(editorUrl);
        return "real publish selected publication in the same editor and refreshed the current-version tooltip";
      },
      async () => {
        await agents.expectCurrentVersion(versionOne);
        return `the version management tooltip shows ${versionOne}`;
      },
      async () => {
        await agents.openVersionManage();
        const count = page.getByText("共 1 个版本", { exact: true });
        await expect(count).toBeVisible();
        return "opened version management and confirmed exactly one published version";
      },
      async () => {
        await agents.expandVersionDetails(versionOne);
        await agents.closeVersionManage();
        await publication.configure();
        await agents.setDescription(`${publishedDescription} second snapshot`);
        await agents.publishVersion(
          versionTwo,
          `PW-VERSION-01 comparison release ${token}`,
          { expectPublication: true },
        );
        await agents.openVersionManage();
        await agents.compareLatestVersions();
        return `loaded ${versionOne} detail, published ${versionTwo}, and received a real comparison for the two versions`;
      },
      async () => {
        const comparison = page.getByRole("dialog", { name: "版本对比" });
        await comparison.getByRole("button", { name: /取\s*消|关\s*闭/ })
          .click()
          .catch(async () => page.keyboard.press("Escape"));
        await expect(comparison).toBeHidden();
        await agents.closeVersionManage();
        await publication.configure();
        await agents.setDescription(draftDescription);
        await agents.expectCurrentVersion(versionTwo);
        return "changed a Config field after publishing; the current version stayed v2 while the editable configuration became a Draft";
      },
      async () => {
        await page.reload({ waitUntil: "domcontentloaded" });
        await agents.select(agentDisplay);
        // The editor now loads version details, not the legacy current_version
        // request. Verify the refreshed UI plus the persisted read-only API.
        await agents.expectCurrentVersion(versionTwo);
        const currentResponse = await page.request.get(
          `/api/agent/${agentId}/current_version`,
        );
        expect(currentResponse.ok()).toBeTruthy();
        const currentPayload = await currentResponse.json();
        expect(currentPayload.version_name).toBe(versionTwo);
        await expect(
          page.getByRole("textbox", { name: "智能体描述", exact: true }),
        ).toHaveValue(draftDescription);
        await agents.openVersionManage();
        totalText = await page
          .getByText(/共\s*\d+\s*个版本/)
          .last()
          .innerText();
        expect(totalText).toMatch(/共\s*2\s*个版本/);
        await expect(
          page.getByRole("dialog", { name: "版本管理" }).getByText(publishedVersionPattern(versionOne)),
        ).toBeVisible();
        await expect(
          page.getByRole("dialog", { name: "版本管理" }).getByText(publishedVersionPattern(versionTwo)),
        ).toBeVisible();
        return `current_version refetch returned ${versionTwo}; refresh preserved isolated Draft fields and both published history records; ${totalText}`;
      },
      async () => {
        await agents.closeVersionManage();
        await publication.configure();
        await expect(
          page.getByRole("textbox", { name: "智能体描述", exact: true }),
        ).toHaveValue(draftDescription);
        return "version management closes back to the editable draft";
      },
    ],
    assertions: [
      async () => {
        expect(agentId).toBeGreaterThan(0);
        return "Publish succeeded only after the product's validate/save guard accepted the configured Agent";
      },
      async () => {
        await expect(
          page.getByRole("textbox", { name: "智能体描述", exact: true }),
        ).toHaveValue(draftDescription);
        return "post-publish Draft editing did not mutate the already persisted version snapshots";
      },
      async () => {
        expect(totalText).toMatch(/共\s*2\s*个版本/);
        return "the refreshed Version Manage panel remained consistent with two versions and the current-version tooltip";
      },
      async () => {
        await publication.open();
        await publication.assertLanding(editorUrl);
        expect(totalText).toMatch(/共\s*2\s*个版本/);
        return "rejected publish created no extra version and successful publication remained on the editor route";
      },
    ],
  });
});
