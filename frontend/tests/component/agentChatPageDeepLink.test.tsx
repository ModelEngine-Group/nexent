// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React from "react";
import { screen } from "@testing-library/dom";
import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";

import Home from "../../app/[locale]/newchat/page";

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
    threadItems: [] as { id: string; custom: { agentId: number } }[],
  },
  thread: { isLoading: false, isRunning: false },
};

const agent = {
  id: "41",
  agent_id: 41,
  name: "medic_2",
  display_name: "Fixed Agent",
  current_version_no: 1,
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
    readOnly,
    onAgentSelected,
    onBack,
  }: {
    selectedAgent: PageAgent | null;
    readOnly: boolean;
    onAgentSelected: (agent: PageAgent) => void;
    onBack: () => void;
  }) => (
    <>
      {selectedAgent ? (
        <div>
          <button disabled={readOnly}>send message</button>
          <div>Agent chat: {selectedAgent.display_name}</div>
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

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

describe("newchat Agent deep-link page wiring", () => {
  beforeEach(() => {
    switchToNewThread.mockReset();
    reloadThreads.mockReset().mockResolvedValue(undefined);
    initializeThread.mockClear();
    runtimeState.threads.threadItems = [];
    updateThreadCustom.mockImplementation(async (custom: { agentId: number }) => {
      runtimeState.threads.threadItems = [{ id: "main-thread", custom }];
    });
    sessionStorage.clear();
    window.history.replaceState({}, "", "/zh/newchat?agent_id=41");
  });

  it("does not resolve an Agent or fetch the full list on ordinary entry", async () => {
    window.history.replaceState({}, "", "/zh/newchat");
    renderPage();
    expect(await screen.findByText("Agent list")).toBeInTheDocument();
    expect(fetchPublishedAgentForChat).not.toHaveBeenCalled();
    expect(fetchPublishedAgentList).not.toHaveBeenCalled();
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
    expect(screen.getByText("send message")).toBeDisabled();
    expect(fetchPublishedAgentForChat).toHaveBeenCalledExactlyOnceWith(41);
    expect(fetchPublishedAgentList).not.toHaveBeenCalled();
  });

  it("ignores an old first-turn receipt and never sends against the wrong binding", async () => {
    const identity = JSON.stringify(["tenant", "user"]);
    sessionStorage.setItem(JSON.stringify(["first-conversation", "chat", identity]),
      JSON.stringify({id: "first-" + "d".repeat(32), body: "{}", text: "test", conversationId: "94"}));
    switchToNewThread.mockResolvedValue(undefined);
    updateThreadCustom.mockImplementationOnce(async () => {
      runtimeState.threads.threadItems = [{ id: "main-thread", custom: { agentId: 46 } }];
    });
    renderPage();
    await vi.waitFor(() => expect(updateThreadCustom).toHaveBeenCalledWith({agentId: 41}));
    expect(screen.getByText("send message")).toBeDisabled();
    expect(window.location.search).toBe("?agent_id=41");
  });

  it("consumes the deep link once and keeps manual selection working", async () => {
    switchToNewThread.mockResolvedValue(undefined);
    const user = userEvent.setup();
    renderPage();

    expect(
      await screen.findByText("Agent chat: Fixed Agent")
    ).toBeInTheDocument();
    await vi.waitFor(() => expect(screen.getByText("send message")).toBeEnabled());
    expect(runtimeMock.thread.composer.setRunConfig).toHaveBeenLastCalledWith({
      custom: expect.objectContaining({agentId: "41", agentVersionNo: 1, threadId: "main-thread"}),
    });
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
    await vi.waitFor(() => expect(screen.getByText("send message")).toBeEnabled());

    await user.click(screen.getByRole("button", { name: "back to list" }));
    expect(reloadThreads).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Agent chat: Fixed Agent")).toBeInTheDocument();

    finishReload();
    expect(await screen.findByText("Agent list")).toBeInTheDocument();
  });
});
