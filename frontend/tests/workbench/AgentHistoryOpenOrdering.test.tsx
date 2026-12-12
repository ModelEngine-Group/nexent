// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";

import {
  AgentHistoryList,
  AgentHistoryViewport,
} from "@/app/newchat/assistant-ui/agent-history-list";
import { conversationService } from "@/services/conversationService";
import { TooltipProvider } from "@/components/ui/tooltip";

// A stable, controllable switchToThread so the test can observe whether the
// Agent selection happens before or after the async thread switch resolves.
const controls = vi.hoisted(() => {
  const order: string[] = [];
  let resolveSwitch: (() => void) | undefined;
  const switchToThread = vi.fn((id: string) => {
    order.push(`switch:${id}`);
    return new Promise<void>((resolve) => {
      resolveSwitch = resolve;
    });
  });
  return {
    order,
    switchToThread,
    resolve: () => resolveSwitch?.(),
    reset: () => {
      order.length = 0;
      resolveSwitch = undefined;
      switchToThread.mockClear();
    },
  };
});

vi.mock("@assistant-ui/react", () => ({
  useAui: () => ({ threads: { switchToThread: controls.switchToThread } }),
  useAuiEvent: () => undefined,
  useAuiState: (selector: (value: unknown) => unknown) =>
    selector({
      threads: { threadItems: [], mainThreadId: undefined },
      thread: { isRunning: false },
    }),
}));

vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: vi.fn() }),
}));

vi.mock("@/app/newchat/assistant-ui/thread-pins", () => ({
  usePinnedThreads: () => ({
    serverPins: [],
    serverPinsRevision: 1,
    canPin: () => true,
    isPinned: () => false,
    togglePin: vi.fn(),
  }),
}));

vi.mock("@/app/newchat/adapter/thread-agent-registry", () => ({
  resolveThreadAgentId: (agentId?: string | number | null) =>
    agentId == null ? null : Number(agentId),
  useThreadAgentOverrides: () => ({}),
}));

vi.mock("react-i18next", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react-i18next")>();
  return { ...actual, useTranslation: () => ({ t: (key: string) => key }) };
});

const queryClients: QueryClient[] = [];

afterEach(async () => {
  controls.reset();
  const clients = queryClients.splice(0);
  await Promise.all(clients.map((client) => client.cancelQueries()));
  clients.forEach((client) => client.clear());
  vi.restoreAllMocks();
});

function renderList(onHistoryAgentSelected: (agentId: number, meta?: unknown) => void) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  queryClients.push(client);
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <AgentHistoryViewport enabled>
          <AgentHistoryList
            searchQuery=""
            onHistoryAgentSelected={onHistoryAgentSelected}
          />
        </AgentHistoryViewport>
      </TooltipProvider>
    </QueryClientProvider>
  );
}

function mockDeletedGroup() {
  vi.spyOn(conversationService, "getAgentGroups").mockResolvedValue({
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
  });
  vi.spyOn(conversationService, "getAgentGroupConversations").mockResolvedValue({
    items: [
      {
        conversation_id: 285,
        conversation_title: "History 285",
        agent_id: 8,
        create_time: 285,
        update_time: 285,
        last_activity_time: 285,
      },
    ],
    pinned_items: [],
    next_cursor: null,
  });
}

it("selects the deleted Agent before the thread switch resolves (no landing-page wait)", async () => {
  mockDeletedGroup();
  const onHistoryAgentSelected = vi.fn((agentId: number) => {
    controls.order.push(`select:${agentId}`);
  });
  renderList(onHistoryAgentSelected);

  fireEvent.click(await screen.findByRole("button", { name: /Deleted Agent/ }));
  const row = await screen.findByText("History 285");
  fireEvent.click(row.closest("button")!);

  // The switch starts, but the selection must already have happened while the
  // switch promise is still pending — otherwise the chat area keeps showing the
  // landing page until the async switch finishes.
  await waitFor(() => expect(controls.switchToThread).toHaveBeenCalledTimes(1));
  expect(onHistoryAgentSelected).toHaveBeenCalledWith(8, {
    agentName: "Deleted Agent",
    agentDeleted: true,
  });
  expect(controls.order[0]).toBe("select:8");

  await act(async () => {
    controls.resolve();
  });
  // One click triggers exactly one switch; no repeated load loop.
  expect(controls.switchToThread).toHaveBeenCalledTimes(1);
});