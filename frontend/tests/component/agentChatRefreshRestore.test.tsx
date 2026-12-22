// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React from "react";
import { screen } from "@testing-library/dom";
import { render, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import Home from "../../app/[locale]/newchat/page";
import { conversationService } from "@/services/conversationService";

const switchToNewThread = vi.fn().mockResolvedValue(undefined);
const reloadThreads = vi.fn().mockResolvedValue(undefined);
const initializeThread = vi.fn().mockResolvedValue(undefined);
const updateThreadCustom = vi.fn().mockResolvedValue(undefined);

const runtimeMock = {
  threads: {
    switchToNewThread,
    reload: reloadThreads,
    getItemById: vi.fn(() => ({
      initialize: initializeThread,
      updateCustom: updateThreadCustom,
    })),
    getState: vi.fn(() => ({ mainThreadId: "main-thread" })),
  },
  thread: { composer: { setRunConfig: vi.fn() } },
};

let runtimeState = {
  threads: {
    mainThreadId: "main-thread" as string | undefined,
    isLoading: false,
    threadItems: [] as Array<{
      id: string;
      remoteId?: string;
      custom?: { agentId?: number | string };
    }>,
  },
  thread: { isLoading: false, isRunning: false },
};

const sidebarState = vi.hoisted(() => ({
  isRestoringView: undefined as boolean | undefined,
  selectedAgentId: undefined as string | undefined,
}));
const queryClientMock = vi.hoisted(() => ({
  ensureQueryData: vi.fn().mockResolvedValue(undefined),
  fetchQuery: vi.fn(({ queryFn }: { queryFn: (context: { signal: AbortSignal }) => Promise<unknown> }) =>
    queryFn({ signal: new AbortController().signal })
  ),
  getQueryState: vi.fn(),
  getQueryData: vi.fn(),
  removeQueries: vi.fn(),
  invalidateQueries: vi.fn().mockResolvedValue(undefined),
  getQueriesData: vi.fn(() => []),
  getQueryCache: vi.fn(() => ({ subscribe: vi.fn(() => () => {}) })),
}));

vi.mock("@tanstack/react-query", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@tanstack/react-query")>();
  return { ...actual, useQueryClient: () => queryClientMock };
});

const agent = {
  id: "41",
  agent_id: 41,
  name: "medic_2",
  display_name: "Fixed Agent",
  current_version_no: 1,
};
const secondAgent = {
  ...agent,
  id: "42",
  agent_id: 42,
  display_name: "Second Agent",
};
type PageAgent = typeof agent;

let capturedRuntimeOptions: Record<string, unknown> | undefined;

vi.mock("@assistant-ui/react", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@assistant-ui/react")>();
  return {
    ...actual,
    AssistantRuntimeProvider: ({ children }: { children: React.ReactNode }) => (
      <>{children}</>
    ),
    useAuiState: <T,>(selector: (state: unknown) => T) =>
      selector(runtimeState),
    useRemoteThreadListRuntime: (options: Record<string, unknown>) => {
      capturedRuntimeOptions = options;
      return runtimeMock;
    },
  };
});

const publishedAgentsFixture = vi.fn(() => ({
  isLoading: false,
  agents: [agent],
}));

vi.mock("next/navigation", () => ({
  useRouter: vi.fn(() => ({
    replace: vi.fn(),
    push: vi.fn(),
  })),
  useParams: vi.fn(() => ({ locale: "zh" })),
}));

vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: undefined }),
}));

vi.mock("../../app/[locale]/newchat/assistant-ui/chat", () => ({
  Chat: ({
    selectedAgent,
    onAgentSelected,
    onBack,
  }: {
    selectedAgent: PageAgent | null;
    onAgentSelected: (agent: PageAgent) => void;
    onBack: () => void;
  }) => {
    return (
      <>
        {selectedAgent ? (
          <div>
            <div>Agent chat: {selectedAgent.display_name}</div>
            <input aria-label="chat draft" defaultValue="Keep this draft" />
            <button onClick={onBack}>back to list</button>
          </div>
        ) : (
          <div>
            <div>Agent list</div>
            <button onClick={() => onAgentSelected(agent)}>select agent</button>
            <button onClick={() => onAgentSelected(secondAgent)}>
              select second agent
            </button>
          </div>
        )}
      </>
    );
  },
}));

vi.mock("../../app/[locale]/newchat/assistant-ui/threadlist-sidebar", () => ({
  ThreadListSidebar: ({
    selectedAgent,
    isRestoringView,
  }: {
    selectedAgent?: PageAgent | null;
    isRestoringView?: boolean;
  }) => {
    sidebarState.isRestoringView = isRestoringView;
    sidebarState.selectedAgentId = selectedAgent?.id;
    return (
      <div>
        {isRestoringView
          ? "sidebar restoring"
          : selectedAgent
            ? "agent history sidebar"
            : "discovery sidebar"}
      </div>
    );
  },
}));

vi.mock("@/services/agentConfigService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/agentConfigService")>()),
  fetchPublishedAgentForChat: async (id: number) => {
    const { agents, isLoading } = publishedAgentsFixture();
    if (isLoading) return new Promise(() => {});
    return agents.find(item => item.agent_id === id) ?? null;
  },
}));
vi.mock("@/hooks/chat/useConversationAgentHistory", () => ({
  useConversationAgentHistory: () => ({ data: undefined }),
}));
vi.mock("@/hooks/chat/useComposerResources", () => ({
  useComposerKnowledgeBases: () => ({ dataUpdatedAt: 0 }),
}));
vi.mock("@/hooks/useConfig", () => ({
  useConfig: () => ({ modelConfig: undefined }),
}));

vi.mock("@/services/conversationService", () => ({
  CONVERSATION_HISTORY_TURN_LIMIT: 20,
  conversationService: {
    getKnowledgeCapabilities: vi.fn().mockResolvedValue(null),
    getById: vi.fn().mockResolvedValue({}),
  },
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const CONVERSATION_KEY = "nexent_last_chat_conversation_id";
const AGENT_KEY = "nexent_last_chat_agent_id";

function renderPage() {
  const client = new QueryClient({defaultOptions: {queries: {retry: false}}});
  return render(<Home />, {
    wrapper: ({children}) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });
}

describe("newchat refresh restore wiring", () => {
  it.each([true, false])(
    "keeps the mounted chat through list refresh while running=%s",
    async (isRunning) => {
      const page = renderPage();
      await userEvent.click(await screen.findByText("select agent"));
      const draft = screen.getByRole("textbox", { name: "chat draft" });
      runtimeState.thread.isRunning = isRunning;
      runtimeState.threads.isLoading = true;
      page.rerender(<Home />);
      expect(screen.getByRole("textbox", { name: "chat draft" })).toBe(draft);
      expect(draft).toHaveValue("Keep this draft");
      runtimeState.threads.isLoading = false;
      page.rerender(<Home />);
      expect(screen.getByRole("textbox", { name: "chat draft" })).toBe(draft);
    }
  );

  it("still gates chat on missing identity and active history loading", async () => {
    runtimeState.threads.mainThreadId = undefined;
    const page = renderPage();
    expect(
      screen.getByText("Agent list").closest("[aria-busy]")
    ).toHaveAttribute("aria-busy", "true");
    runtimeState.threads.mainThreadId = "main-thread";
    page.rerender(<Home />);
    await userEvent.click(await screen.findByText("select agent"));
    runtimeState.thread.isLoading = true;
    page.rerender(<Home />);
    expect(
      screen.getByRole("textbox", { name: "chat draft" }).closest("[aria-busy]")
    ).toHaveAttribute("aria-busy", "true");
    runtimeState.thread.isLoading = false;
    page.rerender(<Home />);
    expect(screen.getByRole("textbox", { name: "chat draft" })).toBeVisible();
  });

  beforeEach(() => {
    publishedAgentsFixture.mockReturnValue({
      isLoading: false,
      agents: [agent],
    });
    switchToNewThread.mockClear().mockResolvedValue(undefined);
    reloadThreads.mockClear().mockResolvedValue(undefined);
    initializeThread.mockClear();
    updateThreadCustom.mockClear();
    capturedRuntimeOptions = undefined;
    sidebarState.isRestoringView = undefined;
    sidebarState.selectedAgentId = undefined;
    queryClientMock.ensureQueryData.mockClear().mockResolvedValue(undefined);
    queryClientMock.invalidateQueries.mockClear().mockResolvedValue(undefined);
    queryClientMock.getQueriesData.mockClear().mockReturnValue([]);
    queryClientMock.getQueryState.mockClear().mockReturnValue(undefined);
    vi.mocked(conversationService.getKnowledgeCapabilities).mockClear();
    window.sessionStorage.clear();
    runtimeState = {
      threads: {
        mainThreadId: "main-thread",
        isLoading: false,
        threadItems: [],
      },
      thread: { isLoading: false, isRunning: false },
    };
    window.history.replaceState({}, "", "/zh/newchat");
  });

  it("passes the last viewed conversation as the runtime's initial thread", () => {
    window.sessionStorage.setItem(CONVERSATION_KEY, "77");
    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <Home />
      </QueryClientProvider>
    );

    expect(capturedRuntimeOptions?.threadId).toBeUndefined();
    expect(capturedRuntimeOptions?.initialThreadId).toBe("77");
  });

  it("keeps the discovery sidebar hidden until the saved conversation restores", async () => {
    window.sessionStorage.setItem(CONVERSATION_KEY, "77");
    const page = renderPage();

    expect(await screen.findByText("sidebar restoring")).toBeVisible();
    expect(screen.queryByText("discovery sidebar")).toBeNull();

    runtimeState = {
      threads: {
        mainThreadId: "77",
        isLoading: false,
        threadItems: [{ id: "77", remoteId: "77", custom: { agentId: 41 } }],
      },
      thread: { isLoading: false, isRunning: false },
    };
    page.rerender(<Home />);

    await waitFor(() =>
      expect(screen.getByText("agent history sidebar")).toBeVisible()
    );
    expect(sidebarState.selectedAgentId).toBe(agent.id);
    expect(sidebarState.isRestoringView).toBe(false);
  });

  it("restores a deleted Agent's history when the selectable list is empty", async () => {
    // Refresh on a conversation whose Agent was the last published one deleted:
    // agents=[] must not block the confirmed-deleted read-only restore.
    window.sessionStorage.setItem(CONVERSATION_KEY, "285");
    publishedAgentsFixture.mockReturnValue({ isLoading: false, agents: [] });
    queryClientMock.getQueriesData.mockReturnValue([
      [
        ["agentConversationGroups", ""],
        {
          pages: [
            {
              items: [
                {
                  group_key: "agent:8",
                  agent_id: 8,
                  agent_name: "Gone",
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
        },
      ],
    ] as never);
    queryClientMock.getQueryState.mockReturnValue({ dataUpdatedAt: 1000 });
    runtimeState = {
      threads: {
        mainThreadId: "285",
        isLoading: false,
        threadItems: [{ id: "285", remoteId: "285", custom: { agentId: 8 } }],
      },
      thread: { isLoading: false, isRunning: false },
    };

    renderPage();

    expect(await screen.findByText("Agent chat: Gone")).toBeVisible();
    expect(sidebarState.selectedAgentId).toBe("8");
  });

  it("starts on the landing when the user returns via navigation, not refresh", () => {
    // First visit: the stored conversation is restored, like a refresh.
    window.sessionStorage.setItem(CONVERSATION_KEY, "77");
    const { unmount } = render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <Home />
      </QueryClientProvider>
    );
    expect(capturedRuntimeOptions?.initialThreadId).toBe("77");

    // Leaving the chat route (e.g. to the agent workbench) runs the unmount
    // cleanup, unlike a browser refresh: the marker must not survive.
    unmount();
    expect(window.sessionStorage.getItem(CONVERSATION_KEY)).toBeNull();

    // Returning through the menu therefore starts on the landing page.
    // (The mocked runtime hook overwrites the captured options on every
    // render, so they can be asserted directly after the second render.)
    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <Home />
      </QueryClientProvider>
    );
    expect(capturedRuntimeOptions?.initialThreadId).toBeUndefined();
    expect(screen.getByText("Agent list")).toBeInTheDocument();
  });

  it("reopens a blank conversation of the stored agent when no conversation was saved", async () => {
    window.sessionStorage.setItem(AGENT_KEY, "41");
    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <Home />
      </QueryClientProvider>
    );

    expect(capturedRuntimeOptions?.initialThreadId).toBeUndefined();
    expect(
      await screen.findByText("Agent chat: Fixed Agent")
    ).toBeInTheDocument();
  });

  it("lets deep-link parameters own the initial screen instead of the stored view", async () => {
    window.sessionStorage.setItem(CONVERSATION_KEY, "77");
    window.sessionStorage.setItem(AGENT_KEY, "41");
    window.history.replaceState({}, "", "/zh/newchat?agent_id=41");
    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <Home />
      </QueryClientProvider>
    );

    expect(capturedRuntimeOptions?.initialThreadId).toBeUndefined();
    // The deep link still selects the agent.
    expect(
      await screen.findByText("Agent chat: Fixed Agent")
    ).toBeInTheDocument();
  });

  it("starts on the landing page when nothing was stored", () => {
    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <Home />
      </QueryClientProvider>
    );

    expect(capturedRuntimeOptions?.initialThreadId).toBeUndefined();
    expect(screen.getByText("Agent list")).toBeInTheDocument();
  });

  it("keeps the saved conversation while the initial view is still loading", () => {
    window.sessionStorage.setItem(CONVERSATION_KEY, "77");
    // Agents are still loading: no view has been established yet, so the
    // marker must survive this window for a second refresh to restore.
    publishedAgentsFixture.mockReturnValue({ isLoading: true, agents: [] });
    try {
      render(
        <QueryClientProvider
          client={
            new QueryClient({ defaultOptions: { queries: { retry: false } } })
          }
        >
          <Home />
        </QueryClientProvider>
      );

      expect(window.sessionStorage.getItem(CONVERSATION_KEY)).toBe("77");
    } finally {
      publishedAgentsFixture.mockImplementation(() => ({
        isLoading: false,
        agents: [agent],
      }));
    }
  });

  it("records the viewed conversation and clears it when returning to the landing", async () => {
    const user = userEvent.setup();
    runtimeState = {
      threads: {
        mainThreadId: "main-thread",
        isLoading: false,
        threadItems: [{ id: "main-thread", remoteId: "88" }],
      },
      thread: { isLoading: false, isRunning: false },
    };
    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <Home />
      </QueryClientProvider>
    );

    await user.click(screen.getByText("select agent"));
    await screen.findByText("Agent chat: Fixed Agent");
    expect(window.sessionStorage.getItem(CONVERSATION_KEY)).toBe("88");
    expect(window.sessionStorage.getItem(AGENT_KEY)).toBeNull();

    await user.click(screen.getByText("back to list"));
    await screen.findByText("Agent list");
    expect(window.sessionStorage.getItem(CONVERSATION_KEY)).toBeNull();
    expect(window.sessionStorage.getItem(AGENT_KEY)).toBeNull();
  });

  it("keeps an explicit Agent selection while the previous thread metadata is still visible", async () => {
    publishedAgentsFixture.mockReturnValue({
      isLoading: false,
      agents: [agent, secondAgent],
    });
    const user = userEvent.setup();
    const page = renderPage();
    await user.click(screen.getByText("select agent"));
    expect(screen.getByText("Agent chat: Fixed Agent")).toBeVisible();
    runtimeState.threads.threadItems = [
      { id: "main-thread", custom: { agentId: 41 } },
    ];
    page.rerender(<Home />);

    await user.click(screen.getByText("back to list"));
    expect(screen.getByText("Agent list")).toBeVisible();
    let finishSwitch!: () => void;
    switchToNewThread.mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          finishSwitch = resolve;
        })
    );
    await user.click(screen.getByText("select second agent"));
    try {
      expect(screen.getByText("Agent chat: Second Agent")).toBeVisible();
    } finally {
      finishSwitch();
    }
    await waitFor(() =>
      expect(updateThreadCustom).toHaveBeenLastCalledWith({ agentId: 42 })
    );
    runtimeState.threads.mainThreadId = "second-thread";
    runtimeState.threads.threadItems = [
      { id: "second-thread", custom: { agentId: 42 } },
    ];
    page.rerender(<Home />);
    expect(screen.getByText("Agent chat: Second Agent")).toBeVisible();
  });

  it("stores the agent id while the user is in an unsent blank conversation", async () => {
    const user = userEvent.setup();
    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <Home />
      </QueryClientProvider>
    );

    await user.click(screen.getByText("select agent"));
    await screen.findByText("Agent chat: Fixed Agent");
    // The mocked runtime keeps the local thread id, so no conversation is
    // stored — only the agent selection survives the refresh.
    expect(window.sessionStorage.getItem(CONVERSATION_KEY)).toBeNull();
    expect(window.sessionStorage.getItem(AGENT_KEY)).toBe("41");
  });

  it("does not load knowledge capabilities when entering an agent chat", async () => {
    renderPage();
    await userEvent.click(screen.getByText("select agent"));
    await screen.findByText("Agent chat: Fixed Agent");
    expect(conversationService.getKnowledgeCapabilities).not.toHaveBeenCalled();
  });
});
