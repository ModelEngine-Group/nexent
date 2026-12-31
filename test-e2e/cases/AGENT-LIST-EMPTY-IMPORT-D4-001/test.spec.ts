// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { journey } from "../../infra/automation/d4/runner/journey";
import importMessages from "../../../frontend/components/agent/locales/zh.json";
import {
  baseUrl,
  installEditor,
  label,
} from "../../infra/automation/d4/fixtures/agent-editor-workflows";

journey(
  "AGENT-LIST-EMPTY-IMPORT-D4-001",
  async ({ page, contract, expect }) => {
    const fixture = await installEditor(page);
    const [precondition] = contract.expectedIds("preconditions");
    const [invalidFile, retry] = contract.expectedIds("steps");
    const [assertion] = contract.expectedIds("assertions");
    const wizard = page.getByRole("dialog", { name: importMessages.title });
    const importButton = page.getByRole("button", {
      name: label("agentConfig.button.import"),
      exact: true,
    });
    const chooseFile = async (file: {
      name: string;
      mimeType: string;
      buffer: Buffer;
    }) => {
      const chooserPromise = page.waitForEvent("filechooser");
      await importButton.click();
      const chooser = await chooserPromise;
      await chooser.setFiles(file);
    };
    await contract.precondition(precondition, async () => {
      expect((await page.request.get(`${baseUrl}/zh/agents`)).ok()).toBe(true);
    });
    await contract.step(invalidFile, async () => {
      await page.goto(`${baseUrl}/zh/agents`);
      await expect(
        page.getByText(label("agentConfig.empty.noAgents")),
      ).toBeVisible();
      await expect(
        page.getByRole("button", {
          name: label("agent.action.create"),
          exact: true,
        }),
      ).toBeVisible();
      await expect(importButton).toBeVisible();

      // A valid empty ZIP consists of the 22-byte end-of-central-directory record.
      const emptyZip = Buffer.alloc(22);
      emptyZip.writeUInt32LE(0x06054b50);
      await chooseFile({
        name: "empty.zip",
        mimeType: "application/zip",
        buffer: emptyZip,
      });
      await expect(
        page.getByText(
          label("businessLogic.config.error.agentImportMissingAgentJson"),
          { exact: true },
        ),
      ).toBeVisible();
      await expect(wizard).toBeHidden();
    });
    await contract.step(retry, async () => {
      await chooseFile({
        name: "fixture-agent.json",
        mimeType: "application/json",
        buffer: Buffer.from(
          JSON.stringify({
            agent_id: 42,
            agent_info: {
              42: {
                name: "fixture_agent",
                display_name: "Imported fixture",
                prompt: "Help with test questions.",
              },
            },
          }),
        ),
      });
      await expect(wizard).toBeVisible();
      await wizard
        .getByRole("button", { name: label("common.cancel"), exact: true })
        .click();
      await expect(wizard).toBeHidden();
    });
    await contract.assertion(assertion, async () => {
      expect(fixture.updates).toEqual([]);
      expect(fixture.creationAttempts).toEqual([]);
      expect(fixture.unexpectedWrites).toEqual([]);
    });
  },
);
