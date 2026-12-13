// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { HistoryThreadTrigger } from "@/app/newchat/assistant-ui/history-thread-trigger";

// The primitive Trigger composes this onClick ahead of its internal switchTo
// (radix composeEventHandlers), so selecting here happens before the switch.
vi.mock("@assistant-ui/react", () => ({
  useAuiState: (selector: (value: unknown) => unknown) =>
    selector({
      threadListItem: { id: "t1" },
      threads: { threadItems: [{ id: "t1", custom: { agentId: 8 } }] },
    }),
  ThreadListItemPrimitive: {
    Trigger: ({
      onClick,
      children,
    }: {
      onClick?: (event: React.MouseEvent) => void;
      children?: React.ReactNode;
    }) => (
      <button type="button" onClick={onClick}>
        {children}
      </button>
    ),
  },
}));

vi.mock("@/app/newchat/adapter/thread-agent-registry", () => ({
  resolveThreadAgentId: (agentId?: string | number | null) =>
    agentId == null ? null : Number(agentId),
  useThreadAgentOverrides: () => ({}),
}));

function renderTrigger(
  queryClient: QueryClient,
  onAgentSelected: (agentId: number, meta?: unknown) => void
) {
  return render(
    <QueryClientProvider client={queryClient}>
      <HistoryThreadTrigger onAgentSelected={onAgentSelected}>
        Open
      </HistoryThreadTrigger>
    </QueryClientProvider>
  );
}

it("forwards the cached deleted-group meta when selecting the history Agent", () => {
  const queryClient = new QueryClient();
  queryClient.setQueryData(["agentConversationGroups", ""], {
    pages: [
      {
        items: [
          {
            group_key: "agent:8",
            agent_id: 8,
            agent_name: "Deleted Agent",
            agent_available: false,
            agent_deleted: true,
            last_activity_time: 0,
            matched_conversation: false,
          },
        ],
        pinned_items: [],
        included_items: [],
        next_cursor: null,
      },
    ],
    pageParams: [null],
  });
  const onAgentSelected = vi.fn();

  renderTrigger(queryClient, onAgentSelected);
  fireEvent.click(screen.getByRole("button", { name: "Open" }));

  expect(onAgentSelected).toHaveBeenCalledWith(8, {
    agentName: "Deleted Agent",
    agentDeleted: true,
  });
});

it("selects with undefined meta when the group is not cached (page fallback applies)", () => {
  const queryClient = new QueryClient();
  const onAgentSelected = vi.fn();

  renderTrigger(queryClient, onAgentSelected);
  fireEvent.click(screen.getByRole("button", { name: "Open" }));

  expect(onAgentSelected).toHaveBeenCalledWith(8, undefined);
});