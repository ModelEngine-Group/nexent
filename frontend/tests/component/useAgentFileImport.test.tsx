// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { act, renderHook } from "@testing-library/react";
import JSZip from "jszip";
import { afterEach, expect, it, vi } from "vitest";
import { useAgentFileImport } from "@/hooks/agent/useAgentFileImport";

const showError = vi.hoisted(() => vi.fn());

vi.mock("antd", () => ({
  App: { useApp: () => ({ message: { error: showError } }) },
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
afterEach(() => vi.restoreAllMocks());

const agent = { agent_id: 42, agent_info: { 42: { name: "fixture_agent" } } };

function textFile(name: string, content: string) {
  const file = new File([content], name);
  Object.defineProperty(file, "text", { value: async () => content });
  return file;
}

function chooseFile(file?: File) {
  vi.spyOn(HTMLInputElement.prototype, "click").mockImplementationOnce(
    function (this: HTMLInputElement) {
      if (!file) {
        this.dispatchEvent(new Event("cancel"));
        return;
      }
      Object.defineProperty(this, "files", { value: [file] });
      this.dispatchEvent(new Event("change"));
    }
  );
}

it.each([
  ["agent.txt", "{}", "agentImportUnsupportedFile"],
  ["agent.json", "{", "agentImportInvalidJson"],
  ["agent.json", "null", "agentImportInvalidStructure"],
  [
    "agent.json",
    '{"agent_id":42,"agent_info":{}}',
    "agentImportInvalidStructure",
  ],
  [
    "agent.json",
    '{"agent_id":42,"agent_info":{"42":[]}}',
    "agentImportInvalidStructure",
  ],
  [
    "agent.json",
    JSON.stringify({ ...agent, mcp_info: "invalid" }),
    "agentImportInvalidStructure",
  ],
  [
    "agent.json",
    JSON.stringify({ ...agent, skills: [null] }),
    "agentImportInvalidStructure",
  ],
  ["agent.zip", "broken ZIP", "agentImportInvalidZip"],
])(
  "reports the rejection of %s (%s) without opening the wizard",
  async (name, content, errorKey) => {
    chooseFile(textFile(name, content));
    const { result } = renderHook(useAgentFileImport);

    await act(async () => result.current.openImport());
    expect(showError).toHaveBeenCalledExactlyOnceWith(
      `businessLogic.config.error.${errorKey}`
    );
    expect(result.current.importData).toBeNull();
  }
);

it("explains a missing root agent.json and lets the user retry with a valid export", async () => {
  const archive = new JSZip().file("nested/agent.json", JSON.stringify(agent));
  chooseFile(
    new File(
      [await archive.generateAsync({ type: "arraybuffer" })],
      "agent.zip"
    )
  );
  const { result } = renderHook(useAgentFileImport);

  await act(async () => result.current.openImport());
  expect(showError).toHaveBeenCalledExactlyOnceWith(
    "businessLogic.config.error.agentImportMissingAgentJson"
  );
  expect(result.current.importData).toBeNull();

  chooseFile(
    textFile("agent.json", JSON.stringify({ ...agent, agent_id: "42" }))
  );
  await act(async () => result.current.openImport());
  expect(result.current.importData).toEqual(agent);
  expect(showError).toHaveBeenCalledTimes(1);
  act(() => result.current.closeImport());
  expect(result.current.importData).toBeNull();
});

it("preserves skill archives from a valid ZIP export", async () => {
  const skill = new JSZip().file("SKILL.md", "fixture skill");
  const skillBytes = await skill.generateAsync({ type: "arraybuffer" });
  const archive = new JSZip()
    .file("agent.json", JSON.stringify(agent))
    .file("skills/fixture.zip", skillBytes);
  chooseFile(
    new File(
      [await archive.generateAsync({ type: "arraybuffer" })],
      "agent.ZIP"
    )
  );
  const { result } = renderHook(useAgentFileImport);

  await act(async () => result.current.openImport());
  expect(result.current.importData).toEqual({
    ...agent,
    skills: [
      {
        skill_name: "fixture",
        skill_zip_base64: await skill.generateAsync({ type: "base64" }),
      },
    ],
  });
  expect(showError).not.toHaveBeenCalled();
});

it("reports an unreadable JSON file and keeps the wizard closed", async () => {
  const file = new File([], "agent.json");
  Object.defineProperty(file, "text", {
    value: vi.fn().mockRejectedValue(new Error("Read failed")),
  });
  chooseFile(file);
  const { result } = renderHook(useAgentFileImport);

  await act(async () => result.current.openImport());
  expect(showError).toHaveBeenCalledExactlyOnceWith(
    "businessLogic.config.error.agentImportReadFailed"
  );
  expect(result.current.importData).toBeNull();
});

it("clears a cancelled file selection without reporting an error", async () => {
  chooseFile();
  const { result } = renderHook(useAgentFileImport);

  await act(async () => result.current.openImport());
  expect(result.current.importData).toBeNull();
  expect(showError).not.toHaveBeenCalled();
});
