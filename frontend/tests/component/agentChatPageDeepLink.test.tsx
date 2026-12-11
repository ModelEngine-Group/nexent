// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React from "react";
import { screen } from "@testing-library/dom";
import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";

import Home from "../../app/[locale]/newchat/page";
import { getHostedSession } from "@/services/hostedAgentService";

const renderPage = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Home />
    </QueryClientProvider>
  );

vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { id: "user", tenantId: "tenant" } }),
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({ enableAidpKnowledge: false }),
}));

const switchToNewThread = vi.fn();
const reloadThreads = vi.fn();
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

const runtimeState = {
  threads: {
    mainThreadId: "main-thread",
    isLoading: false,
    threadItems: [] as Array<{
      id: string;
      remoteId: string;
      custom: { agentId: number };
    }>,
  },
  thread: { isLoading: false, isRunning: false },
};

const agent = {
  id: "41",
  agent_id: 41,
  name: "medic_2",
  display_name: "Fixed Agent",
  current_version_no: 1,
  execution_mode: "native",
};
type PageAgent = typeof agent;

vi.mock("@assistant-ui/react", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@assistant-ui/react")>();
  return {
    ...actual,
    AssistantRuntimeProvider: ({ children }: { children: React.ReactNode }) => (
      <>{children}</>
    ),
    useAuiState: <T,>(selector: (state: unknown) => T) =>
      selector(runtimeState),
    useRemoteThreadListRuntime: () => runtimeMock,
  };
});

const fetchPublishedAgentForChat = vi.fn(async (id: number) =>
  id === 41 ? agent : null
);
const fetchPublishedAgentList = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: vi.fn(() => ({
    replace: vi.fn(),
    push: vi.fn(),
  })),
  useParams: vi.fn(() => ({ locale: "zh" })),
}));

vi.mock("../../app/[locale]/newchat/assistant-ui/chat", () => ({
  Chat: ({
    selectedAgent,
    isLoadingAgents,
    readOnly,
    readOnlyReason,
    onAgentSelected,
    onBack,
  }: {
    selectedAgent: PageAgent | null;
    isLoadingAgents: boolean;
    readOnly: boolean;
    readOnlyReason?: string;
    onAgentSelected: (agent: PageAgent) => void;
    onBack: () => void;
  }) => (
    <>
      {selectedAgent ? (
        <div>
          <div>Agent chat: {selectedAgent.display_name}</div>
          <button disabled={readOnly}>send message</button>
          {readOnlyReason}
          <button onClick={onBack}>back to list</button>
        </div>
      ) : (
        <div>
          <div>Agent list</div>
          <button onClick={() => onAgentSelected(agent)}>select agent</button>
        </div>
      )}
    </>
  ),
}));

vi.mock("../../app/[locale]/newchat/assistant-ui/threadlist-sidebar", () => ({
  ThreadListSidebar: () => <div>thread list</div>,
}));

vi.mock("@/services/agentConfigService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/agentConfigService")>()),
  fetchPublishedAgentForChat: (id: number) => fetchPublishedAgentForChat(id),
  fetchPublishedAgentList: () => fetchPublishedAgentList(),
}));
vi.mock("@/hooks/chat/useComposerResources", () => ({
  useComposerKnowledgeBases: () => ({ dataUpdatedAt: 0 }),
}));
vi.mock("../../app/[locale]/newchat/assistant-ui/agent-landing", () => ({
  AgentLandingPage: ({
    onSelectAgent,
  }: {
    onSelectAgent: (agent: PageAgent) => void;
  }) => (
    <div>
      <div>Agent list</div>
      <button onClick={() => onSelectAgent(agent)}>select agent</button>
    </div>
  ),
}));

vi.mock("@/hooks/useConfig", () => ({
  useConfig: () => ({ modelConfig: undefined }),
}));

vi.mock("@/services/conversationService", () => ({
  conversationService: {
    getKnowledgeCapabilities: vi.fn().mockResolvedValue(null),
    getById: vi.fn().mockResolvedValue({}),
  },
}));
vi.mock("@/services/hostedAgentService", () => ({
  getHostedSession: vi.fn(),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

describe("newchat Agent deep-link page wiring", () => {
  beforeEach(() => {
    switchToNewThread.mockReset();
    reloadThreads.mockReset().mockResolvedValue(undefined);
    initializeThread.mockClear();
    updateThreadCustom.mockClear();
    runtimeState.threads.mainThreadId = "main-thread";
    runtimeState.threads.threadItems = [];
    window.history.replaceState({}, "", "/zh/newchat?agent_id=41");
  });

  it("does not resolve an Agent or fetch the full list on ordinary entry", async () => {
    window.history.replaceState({}, "", "/zh/newchat");
    renderPage();
    expect(await screen.findByText("Agent list")).toBeInTheDocument();
    expect(fetchPublishedAgentForChat).not.toHaveBeenCalled();
    expect(fetchPublishedAgentList).not.toHaveBeenCalled();
  });

  it("restores an archived hosted conversation with a read-only composer", async () => {
    const threadId = "128";
    window.history.replaceState({}, "", "/zh/newchat");
    window.sessionStorage.setItem("nexent_last_chat_conversation_id", threadId);
    runtimeState.threads.mainThreadId = threadId;
    runtimeState.threads.threadItems = [
      { id: threadId, remoteId: threadId, custom: { agentId: agent.agent_id } },
    ];
    fetchPublishedAgentForChat.mockResolvedValueOnce({
      ...agent,
      execution_mode: "hosted",
    });
    vi.mocked(getHostedSession).mockResolvedValue({
      conversation_id: 128,
      status: "archived",
    });
    renderPage();
    expect(
      await screen.findByText("hostedAgent.archivedSession")
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "send message" })).toBeDisabled();
    expect(getHostedSession).toHaveBeenCalledWith(41, 128, expect.anything());
  });

  it("selects the target Agent even while the runtime thread switch is pending", async () => {
    switchToNewThread.mockImplementation(
      () => new Promise<void>(() => undefined)
    );
    renderPage();

    expect(
      await screen.findByText("Agent chat: Fixed Agent")
    ).toBeInTheDocument();
    expect(switchToNewThread).toHaveBeenCalledTimes(1);
    expect(fetchPublishedAgentForChat).toHaveBeenCalledExactlyOnceWith(41);
    expect(fetchPublishedAgentList).not.toHaveBeenCalled();
  });

  it("consumes the deep link once and keeps manual selection working", async () => {
    switchToNewThread.mockResolvedValue(undefined);
    const user = userEvent.setup();
    renderPage();

    expect(
      await screen.findByText("Agent chat: Fixed Agent")
    ).toBeInTheDocument();
    // The deep link starts exactly one dedicated thread and binds the agent to
    // it.
    expect(switchToNewThread).toHaveBeenCalledTimes(1);
    expect(initializeThread).toHaveBeenCalledTimes(1);
    // The page normalises the Agent id before binding it to the thread.
    expect(updateThreadCustom).toHaveBeenCalledWith({
      agentId: Number(agent.id),
    });

    await user.click(screen.getByRole("button", { name: "back to list" }));
    expect(await screen.findByText("Agent list")).toBeInTheDocument();
    expect(reloadThreads).toHaveBeenCalledTimes(1);
    // Returning to the list must not consume the deep link a second time.
    expect(initializeThread).toHaveBeenCalledTimes(1);

    const switchesBeforeManual = switchToNewThread.mock.calls.length;
    await user.click(screen.getByRole("button", { name: "select agent" }));
    expect(
      await screen.findByText("Agent chat: Fixed Agent")
    ).toBeInTheDocument();
    // A manual selection starts its own thread so the chosen agent never writes
    // into the thread that was left behind.
    expect(switchToNewThread.mock.calls.length).toBe(switchesBeforeManual + 1);
    expect(initializeThread).toHaveBeenCalledTimes(2);
    expect(updateThreadCustom).toHaveBeenLastCalledWith({
      agentId: Number(agent.id),
    });
  });

  it("reloads the saved conversation before returning to the Agent list", async () => {
    switchToNewThread.mockResolvedValue(undefined);
    let finishReload!: () => void;
    reloadThreads.mockImplementation(
      () =>
        new Promise<void>((resolve) => {
          finishReload = resolve;
        })
    );
    const user = userEvent.setup();
    renderPage();

    await screen.findByText("Agent chat: Fixed Agent");

    await user.click(screen.getByRole("button", { name: "back to list" }));
    expect(reloadThreads).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Agent chat: Fixed Agent")).toBeInTheDocument();

    finishReload();
    expect(await screen.findByText("Agent list")).toBeInTheDocument();
  });
});
