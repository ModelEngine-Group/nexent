// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { beforeEach, describe, expect, it, vi } from "vitest";
import { queryClient } from "@/lib/queryClient";
import { useAgentStore } from "@/stores/agentStore";
import { updateAgentInfo } from "@/services/agentConfigService";
import type { Agent } from "@/types/agentConfig";
import type { GrantDraft } from "@/types/resourceGrant";

vi.mock("@/services/agentConfigService", () => ({
  updateAgentInfo: vi.fn(),
  updateToolConfig: vi.fn(),
  searchToolConfig: vi.fn(),
}));

const agent: Agent = {
  id: "42",
  name: "test",
  model: "model",
  description: "unchanged",
  max_step: 10,
  provide_run_summary: true,
  enable_context_manager: true,
  permission: "EDIT",
  tools: [],
  skills: [],
};

// The draft keeps the group names for its summary.
const GRANT: GrantDraft = {
  scope: "groups",
  items: [
    { group_id: 2, action: "edit", group_name: "内科", group_path: "内科" },
    {
      group_id: 1,
      action: "view",
      group_name: "医务科",
      group_path: "医务科",
    },
  ],
};

describe("Agent draft grant", () => {
  beforeEach(() => {
    useAgentStore.getState().reset();
    queryClient.clear();
    vi.mocked(updateAgentInfo).mockReset();
    vi.mocked(updateAgentInfo).mockResolvedValue({
      success: true,
      data: { agent_id: 42 },
      message: "",
      error: undefined,
    });
    useAgentStore.getState().initialize(agent);
  });

  it("sends a confirmed grant with group ids and permissions only", async () => {
    useAgentStore.getState().updateAgentConfig({ grant: GRANT });
    expect(await useAgentStore.getState().waitForIdle()).toBe(true);

    expect(updateAgentInfo).toHaveBeenCalledExactlyOnceWith({
      agent_id: 42,
      grant: {
        scope: "groups",
        items: [
          { group_id: 2, action: "edit" },
          { group_id: 1, action: "view" },
        ],
      },
    });
    expect(useAgentStore.getState().editedAgent?.grant).toEqual(GRANT);
    expect(useAgentStore.getState().savedAgent?.grant).toEqual(GRANT);
  });

  it("sends an empty grant, which removes every group grant", async () => {
    useAgentStore
      .getState()
      .updateAgentConfig({ grant: { scope: "groups", items: [] } });
    expect(await useAgentStore.getState().waitForIdle()).toBe(true);

    expect(updateAgentInfo).toHaveBeenCalledExactlyOnceWith({
      agent_id: 42,
      grant: { scope: "groups", items: [] },
    });
  });

  it("refreshes the stored grants of the Agent and of the groups after the save", async () => {
    const invalidate = vi
      .spyOn(queryClient, "invalidateQueries")
      .mockResolvedValue(undefined);

    useAgentStore.getState().updateAgentConfig({ grant: GRANT });
    expect(await useAgentStore.getState().waitForIdle()).toBe(true);

    expect(invalidate).toHaveBeenCalledWith({
      queryKey: ["resource-grant", "agent", "42"],
    });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["grants-by-group"] });
    invalidate.mockRestore();
  });

  it("does not send the grant again with a later change", async () => {
    useAgentStore.getState().updateAgentConfig({ grant: GRANT });
    expect(await useAgentStore.getState().waitForIdle()).toBe(true);
    useAgentStore.getState().updateAgentConfig({ is_a2a: true });
    expect(await useAgentStore.getState().waitForIdle()).toBe(true);

    expect(updateAgentInfo).toHaveBeenCalledTimes(2);
    expect(updateAgentInfo).toHaveBeenLastCalledWith({
      agent_id: 42,
      is_a2a: true,
    });
  });

  it("sends nothing for a read-only Agent", async () => {
    useAgentStore.getState().initialize({ ...agent, permission: "READ_ONLY" });
    useAgentStore.getState().updateAgentConfig({ grant: GRANT });
    await useAgentStore.getState().waitForIdle();

    expect(updateAgentInfo).not.toHaveBeenCalled();
    expect(useAgentStore.getState().editedAgent?.grant).toBeUndefined();
  });

  it("drops a rejected grant and shows the stored grants again", async () => {
    vi.mocked(updateAgentInfo).mockResolvedValueOnce({
      success: false,
      data: null,
      message: "rejected",
      error: undefined,
    });
    useAgentStore.getState().updateAgentConfig({ grant: GRANT });
    expect(await useAgentStore.getState().waitForIdle()).toBe(false);

    // Without a draft the grant field reads the stored grants again.
    expect(useAgentStore.getState().editedAgent?.grant).toBeUndefined();
    expect(useAgentStore.getState().lastSaveFailed).toBe(true);
    expect(useAgentStore.getState().saveError).toEqual(new Error("rejected"));

    useAgentStore.getState().updateAgentConfig({ grant: GRANT });
    expect(await useAgentStore.getState().waitForIdle()).toBe(true);
    expect(useAgentStore.getState().editedAgent?.grant).toEqual(GRANT);
    expect(useAgentStore.getState().saveError).toBeNull();
  });

  it("no longer carries the legacy group columns in the draft", async () => {
    useAgentStore
      .getState()
      .initialize({ ...agent, group_ids: [3], ingroup_permission: "EDIT" });
    expect(useAgentStore.getState().editedAgent).not.toHaveProperty(
      "group_ids"
    );
    expect(useAgentStore.getState().editedAgent).not.toHaveProperty(
      "ingroup_permission"
    );

    useAgentStore.getState().updateAgentConfig({ is_main_agent: false });
    expect(await useAgentStore.getState().waitForIdle()).toBe(true);
    expect(updateAgentInfo).toHaveBeenCalledExactlyOnceWith({
      agent_id: 42,
      is_main_agent: false,
    });
  });
});
