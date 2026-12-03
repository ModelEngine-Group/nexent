// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  createDeletedAgentPlaceholder,
  findCachedHistoryAgentMeta,
  isDeletedAgentSelection,
  resolveHistoryAgentSelection,
  useDeletedHistoryAgentMeta,
} from "@/app/newchat/deletedAgentHistory";
import type { Agent } from "@/types/agentConfig";
import type { AgentConversationGroup } from "@/types/conversation";

const liveAgent = {
  id: "7",
  name: "live",
  display_name: "Live",
  description: "",
  model: "m",
  max_step: 8,
  provide_run_summary: false,
  tools: [],
} as Agent;

function deletedGroup(agentId: number, name: string): AgentConversationGroup {
  return {
    group_key: `agent:${agentId}`,
    agent_id: agentId,
    agent_name: name,
    agent_available: false,
    agent_deleted: true,
    last_activity_time: 0,
    matched_conversation: false,
  };
}

describe("createDeletedAgentPlaceholder", () => {
  it("uses the provided name, marks deletion and keeps a minimal contract", () => {
    const placeholder = createDeletedAgentPlaceholder(8, "Deleted Agent");
    expect(placeholder.id).toBe("8");
    expect(placeholder.name).toBe("Deleted Agent");
    expect(placeholder.display_name).toBe("Deleted Agent");
    expect(placeholder.is_deleted).toBe(true);
    expect(placeholder.is_available).toBe(false);
    expect(placeholder.tools).toEqual([]);
    expect(isDeletedAgentSelection(placeholder)).toBe(true);
  });

  it.each([undefined, null, "   "])("falls back to Agent #id for name %s", (name) => {
    expect(createDeletedAgentPlaceholder(8, name).name).toBe("Agent #8");
  });

  it("does not mark a live agent as deleted", () => {
    expect(isDeletedAgentSelection(liveAgent)).toBe(false);
    expect(isDeletedAgentSelection(null)).toBe(false);
  });
});

describe("resolveHistoryAgentSelection", () => {
  it("returns the matched live agent unchanged", () => {
    expect(resolveHistoryAgentSelection([liveAgent], 7)).toBe(liveAgent);
  });

  it("builds a read-only placeholder for a confirmed-deleted agent", () => {
    const resolved = resolveHistoryAgentSelection([liveAgent], 8, {
      agentDeleted: true,
      agentName: "Gone",
    });
    expect(resolved?.id).toBe("8");
    expect(resolved?.name).toBe("Gone");
    expect(isDeletedAgentSelection(resolved)).toBe(true);
  });

  it("returns null for an unconfirmed miss so the normal path is unchanged", () => {
    expect(resolveHistoryAgentSelection([liveAgent], 8)).toBeNull();
    expect(
      resolveHistoryAgentSelection([liveAgent], 8, { agentDeleted: false })
    ).toBeNull();
  });
});

describe("findCachedHistoryAgentMeta", () => {
  it("reads infinite group pages and reports unknown ids as undefined", () => {
    const queryClient = new QueryClient();
    queryClient.setQueryData(["agentConversationGroups", ""], {
      pages: [
        {
          items: [deletedGroup(8, "Gone")],
          pinned_items: [],
          included_items: [],
          next_cursor: null,
        },
      ],
      pageParams: [null],
    });

    expect(findCachedHistoryAgentMeta(queryClient, 8)).toEqual({
      agentName: "Gone",
      agentDeleted: true,
    });
    expect(findCachedHistoryAgentMeta(queryClient, 99)).toBeUndefined();
  });

  it("reads the active-group include page", () => {
    const queryClient = new QueryClient();
    queryClient.setQueryData(["activeAgentConversationGroup", "", 8], {
      items: [],
      pinned_items: [],
      included_items: [deletedGroup(8, "Gone")],
      next_cursor: null,
    });

    expect(findCachedHistoryAgentMeta(queryClient, 8)).toEqual({
      agentName: "Gone",
      agentDeleted: true,
    });
  });
});

describe("findCachedHistoryAgentMeta freshness aggregation", () => {
  function seedGroup(
    queryClient: QueryClient,
    search: string,
    group: AgentConversationGroup,
    updatedAt: number
  ) {
    const now = vi.spyOn(Date, "now").mockReturnValue(updatedAt);
    queryClient.setQueryData(["agentConversationGroups", search], {
      pages: [
        {
          items: [group],
          pinned_items: [],
          included_items: [],
          next_cursor: null,
        },
      ],
      pageParams: [null],
    });
    now.mockRestore();
  }

  it("prefers the newest query when a stale search cache says live", () => {
    const queryClient = new QueryClient();
    seedGroup(
      queryClient,
      "old",
      { ...deletedGroup(8, "Gone"), agent_deleted: false, agent_available: true },
      1000
    );
    seedGroup(queryClient, "new", deletedGroup(8, "Gone"), 2000);

    expect(findCachedHistoryAgentMeta(queryClient, 8)).toEqual({
      agentName: "Gone",
      agentDeleted: true,
    });
  });

  it("takes the newest value even when it flips back to live", () => {
    const queryClient = new QueryClient();
    seedGroup(queryClient, "old", deletedGroup(8, "Gone"), 1000);
    seedGroup(
      queryClient,
      "new",
      { ...deletedGroup(8, "Gone"), agent_deleted: false, agent_available: true },
      2000
    );

    expect(findCachedHistoryAgentMeta(queryClient, 8)).toEqual({
      agentName: "Gone",
      agentDeleted: false,
    });
  });

  it("breaks equal timestamps conservatively toward deleted", () => {
    const queryClient = new QueryClient();
    seedGroup(
      queryClient,
      "live",
      { ...deletedGroup(8, "Gone"), agent_deleted: false, agent_available: true },
      1000
    );
    seedGroup(queryClient, "deleted", deletedGroup(8, "Gone"), 1000);

    expect(findCachedHistoryAgentMeta(queryClient, 8)?.agentDeleted).toBe(true);
  });
});

describe("useDeletedHistoryAgentMeta", () => {
  it("reacts once the group cache confirms the deletion", () => {
    const queryClient = new QueryClient();
    const { result } = renderHook(() => useDeletedHistoryAgentMeta(queryClient, 8));
    expect(result.current).toBeNull();

    act(() => {
      queryClient.setQueryData(["activeAgentConversationGroup", "", 8], {
        items: [],
        pinned_items: [],
        included_items: [deletedGroup(8, "Gone")],
        next_cursor: null,
      });
    });

    expect(result.current).toEqual({ agentDeleted: true, agentName: "Gone" });
  });

  it("stays null for a live cached group", () => {
    const queryClient = new QueryClient();
    queryClient.setQueryData(["agentConversationGroups", ""], {
      pages: [
        {
          items: [{ ...deletedGroup(7, "Live"), agent_deleted: false, agent_available: true }],
          pinned_items: [],
          included_items: [],
          next_cursor: null,
        },
      ],
      pageParams: [null],
    });
    const { result } = renderHook(() => useDeletedHistoryAgentMeta(queryClient, 7));
    expect(result.current).toBeNull();
  });
});