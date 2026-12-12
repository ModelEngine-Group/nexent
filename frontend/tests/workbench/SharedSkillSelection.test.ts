// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { beforeEach, describe, expect, it, vi } from "vitest";
import { searchAgentInfo, updateAgentInfo } from "@/services/agentConfigService";
import { useAgentStore } from "@/stores/agentStore";
import type { Agent, Skill } from "@/types/agentConfig";

vi.mock("@/services/agentConfigService", () => ({
  searchAgentInfo: vi.fn(),
  updateAgentInfo: vi.fn(),
}));

const agent: Agent = {
  id: "42", name: "editor", model: "model", description: "", max_step: 5, provide_run_summary: true,
  permission: "EDIT", tools: [], skills: [], sub_agent_id_list: [],
};
const shared: Skill = {
  skill_id: 71, name: "Tavily", description: "", source: "official", config_source: "tool",
  config_values: { limit: 5, images: true },
};
const legacy: Skill = {
  skill_id: 73, name: "Custom", description: "", source: "custom", config_values: { limit: 3 },
};
const tool = { id: "72", name: "tavily_search", source: "local" };

function mockDraftRead() {
  const data = {
    ...agent,
    tools: [tool],
    skills: [{ ...shared, config_values: { limit: 9, images: false } }, legacy],
  } as NonNullable<Awaited<ReturnType<typeof searchAgentInfo>>["data"]>;
  vi.mocked(searchAgentInfo).mockResolvedValue({ success: true, message: "", data });
  return data;
}

describe("Agent Skill selection save", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    useAgentStore.getState().initialize(agent);
    vi.mocked(updateAgentInfo).mockResolvedValue({
      success: true, data: { agent_id: 42 }, message: "", error: undefined,
    });
  });

  it("sends only edited shared fields, preserves legacy writes and applies the linked Tool", async () => {
    const data = mockDraftRead();
    const store = useAgentStore.getState();
    store.updateDraft({ description: "local edit" });
    await expect(store.saveSkillSelection([shared, legacy], { 71: { images: false } })).resolves.toBe(true);
    expect(updateAgentInfo).toHaveBeenNthCalledWith(1, { agent_id: 42, description: "local edit" });
    expect(updateAgentInfo).toHaveBeenNthCalledWith(2, {
      agent_id: 42, enabled_skill_ids: [71, 73],
      skill_instances: [
        { skill_id: 71, enabled: true, config_values: { images: false } },
        { skill_id: 73, enabled: true, config_values: { limit: 3 } },
      ],
    });
    expect(searchAgentInfo).toHaveBeenCalledExactlyOnceWith(42, undefined, 0);
    const expected = { skills: data?.skills, tools: data?.tools, description: "local edit" };
    expect(useAgentStore.getState().editedAgent).toMatchObject(expected);
    expect(useAgentStore.getState().savedAgent).toMatchObject(expected);
  });

  it("keeps the previous state when the selection is rejected and accepts retry", async () => {
    mockDraftRead();
    vi.mocked(updateAgentInfo).mockResolvedValueOnce({
      success: false, data: null, message: "Conflict", error: undefined,
    });
    const store = useAgentStore.getState();
    await expect(store.saveSkillSelection([shared])).rejects.toThrow("Conflict");
    expect(useAgentStore.getState().editedAgent?.skills).toEqual([]);
    expect(searchAgentInfo).not.toHaveBeenCalled();
    await expect(store.saveSkillSelection([shared])).resolves.toBe(true);
    expect(updateAgentInfo).toHaveBeenLastCalledWith({
      agent_id: 42, enabled_skill_ids: [71],
      skill_instances: [{ skill_id: 71, enabled: true, config_values: {} }],
    });
  });
});


describe("pending mail settings", () => {
  it.each(["send", "receive"])("drops only disabled %s edits", async (operation) => {
    const { pruneMailEdits } = await import("@/lib/mailConfig");
    const disabled = "email_" + operation;
    const other = operation === "send" ? "email_receive" : "email_send";
    const edits = { [disabled + "__timeout"]: 17, [other + "__timeout"]: 9, [disabled + "_enabled"]: false };
    expect(pruneMailEdits(edits, edits)).toEqual({
      [other + "__timeout"]: 9, [disabled + "_enabled"]: false,
    });
    expect(pruneMailEdits({ [disabled + "__password"]: "pending" }, { [disabled + "_enabled"]: false })).toEqual({});
  });
});
