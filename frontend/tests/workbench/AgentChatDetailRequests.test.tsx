// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { act, render, waitFor } from "@testing-library/react";
import { StrictMode, type ComponentProps } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { AssistantRuntime } from "@assistant-ui/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import Home from "@/app/newchat/page";
import { remoteChatModelAdapter } from "@/app/newchat/adapter/remote-chat-model-adapter";
import * as agentConfigService from "@/services/agentConfigService";
import {
  CONVERSATION_HISTORY_TURN_LIMIT,
  conversationService,
} from "@/services/conversationService";
import type { useFirstConversationSubmission } from "@/hooks/chat/useFirstConversationSubmission";
import type { ApiConversationDetail } from "@/types/conversation";
import type { KnowledgeScopeResolution } from "@/types/knowledgeScope";

const fixture = vi.hoisted(() => ({
  user: { id: "user", tenantId: "tenant" },
  router: { replace: vi.fn() },
  agents: [7, 8].map((id) => ({
    id: String(id),
    agent_id: id,
    name: id === 7 ? "Analyst" : "Researcher",
    current_version_no: 3,
    description: "Test agent",
    model: "test-model",
    max_step: 1,
    provide_run_summary: false,
    tools: [],
  })),
}));
let runtime: AssistantRuntime;
let chat: ComponentProps<typeof import("@/app/newchat/assistant-ui/chat").Chat>;
const clients: QueryClient[] = [];

vi.mock("@assistant-ui/react", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@assistant-ui/react")>();
  return {
    ...actual,
    useRemoteThreadListRuntime: (
      options: Parameters<typeof actual.useRemoteThreadListRuntime>[0]
    ) => {
      runtime = actual.useRemoteThreadListRuntime(options);
      return runtime;
    },
  };
});

vi.mock("next/navigation", () => ({
  useRouter: () => fixture.router,
  useParams: () => ({ locale: "zh" }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: fixture.user }),
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({ enableAidpKnowledge: false }),
}));
vi.mock("@/hooks/chat/useComposerResources", () => ({
  useComposerKnowledgeBases: () => ({ dataUpdatedAt: 0 }),
}));
vi.mock("@/hooks/chat/useConversationAgentHistory", () => ({
  useConversationAgentHistory: () => ({ data: [] }),
}));
vi.mock("@/hooks/useConfig", () => ({ useConfig: () => ({}) }));
vi.mock(
  "@/app/newchat/adapter/remote-chat-model-adapter",
  async (importOriginal) => ({
    ...(await importOriginal<object>()),
    remoteChatModelAdapter: { run: vi.fn(async function* () {}) },
  })
);
vi.mock("@/app/newchat/adapter/attachment-adapter", () => ({
  createNewChatAttachmentAdapter: () => undefined,
}));
vi.mock("@/app/newchat/assistant-ui/composer-tools", () => ({
  ComposerAttachment: () => null,
  ComposerDictation: () => null,
}));
vi.mock("@/app/newchat/assistant-ui/threadlist-sidebar", () => ({
  ThreadListSidebar: () => null,
}));
vi.mock("@/app/newchat/assistant-ui/chat", () => ({
  Chat: (props: typeof chat) => {
    chat = props;
    return null;
  },
}));

function detail(id: string): ApiConversationDetail {
  return {
    conversation_id: id,
    conversation_title: `Saved ${id}`,
    agent_id: 7,
    create_time: 0,
    runtime_metadata: { key: id },
    runtime_metadata_version: 4,
    knowledge_scope: {
      schema_version: 1,
      local: { mode: "override", knowledge_ids: [id] },
      aidp: { mode: "inherit", kds_ids: [] },
    },
    message: [
      { role: "user", message_id: Number(id), message: `Question ${id}` },
    ],
  };
}

function mount(client = new QueryClient()) {
  clients.push(client);
  return render(
    <QueryClientProvider client={client}>
      <StrictMode>
        <Home />
      </StrictMode>
    </QueryClientProvider>
  );
}
async function restored(id: string) {
  await waitFor(() => {
    expect(chat.conversationId).toBe(Number(id));
    expect(chat.runtimeMetadata).toEqual({ key: id });
    expect(chat.knowledgeScope?.local.knowledge_ids).toEqual([id]);
    expect(chat.selectedAgent?.id).toBe("7");
    expect(runtime.thread.getState().messages[0]?.content).toEqual([
      { type: "text", text: `Question ${id}` },
    ]);
  });
}

beforeEach(() => {
  window.history.replaceState({}, "", "/zh/newchat?conversation_id=42");
  sessionStorage.clear();
  fixture.user = { id: "user", tenantId: "tenant" };
  vi.spyOn(agentConfigService, "fetchPublishedAgentForChat").mockImplementation(
    async (id) => fixture.agents.find((agent) => agent.agent_id === id) ?? null
  );
  vi.spyOn(conversationService, "getById").mockImplementation(async (id) =>
    detail(id)
  );
  vi.spyOn(conversationService, "getDetail").mockImplementation(async (id) => ({
    code: 0,
    data: [detail(String(id))],
    message: "ok",
  }));
  vi.spyOn(conversationService, "getList").mockResolvedValue({
    items: [42, 43].map((id) => ({
      conversation_id: id,
      agent_id: 7,
      conversation_title: `Saved ${id}`,
      create_time: 0,
      update_time: 0,
    })),
    metadata: { total: 2, today: 0, last_7_days: 0, older: 2 },
  });
  vi.spyOn(conversationService, "getWorkbenchPins").mockResolvedValue({
    items: [],
  });
  vi.spyOn(conversationService, "getKnowledgeCapabilities").mockResolvedValue(
    null as never
  );
});
afterEach(() => clients.splice(0).forEach((client) => client.clear()));

it("shares route, actual history, metadata, scope and late resume reads per Agent-chat activation", async () => {
  const client = new QueryClient();
  const first = mount(client);
  await restored("42");
  expect(conversationService.getById).toHaveBeenCalledExactlyOnceWith("42", {
    turnLimit: CONVERSATION_HISTORY_TURN_LIMIT,
  });
  expect(conversationService.getDetail).not.toHaveBeenCalled();
  await act(async () => {
    await runtime.threads.switchToThread("43");
  });
  await restored("43");
  await act(async () => {
    await runtime.threads.switchToThread("42");
  });
  await restored("42");
  expect(
    vi.mocked(conversationService.getById).mock.calls.map(([id]) => id)
  ).toEqual(["42", "43", "42"]);
  await act(async () => {
    await runtime.threads.switchToThread("42");
  });
  expect(conversationService.getById).toHaveBeenCalledTimes(3);
  first.unmount();
  mount(client);
  await restored("42");
  expect(conversationService.getById).toHaveBeenCalledTimes(4);
  expect(fixture.router.replace).not.toHaveBeenCalled();
});

it("restores the first send from the actual Agent URL after its receipt is gone", async () => {
  window.history.replaceState({}, "", "/zh/newchat?agent_id=7&keep=1#messages");
  vi.spyOn(conversationService, "getFirstSubmission").mockResolvedValue({
    conversation_id: 42,
    run_id: "run",
    status: "admitted",
    title: "First",
  });
  const first = mount();
  await waitFor(() => expect(chat.selectedAgent?.id).toBe("7"));
  await act(async () => {
    runtime.thread.composer.setText("Question 42");
    runtime.thread.composer.send();
  });
  const run = vi.mocked(remoteChatModelAdapter.run);
  const { firstSubmission, onServerConversationId } = run.mock.lastCall![0]
    .runConfig.custom as {
    firstSubmission: ReturnType<
      typeof useFirstConversationSubmission
    >["handle"];
    onServerConversationId: (
      id: string,
      query: string,
      managed: boolean
    ) => void;
  };
  await act(async () => {
    const key = firstSubmission.begin("{}", "Question 42");
    firstSubmission.acknowledged(key, "42", true, vi.fn());
    onServerConversationId("42", "Question 42", true);
  });
  await waitFor(() => expect(chat.conversationId).toBe(42));
  expect(window.location.search).toBe("?keep=1&conversation_id=42");
  expect(window.location.hash).toBe("#messages");
  first.unmount();
  run.mockClear();
  mount();
  await restored("42");
  expect(run).not.toHaveBeenCalled();
  await act(async () => runtime.threads.switchToThread("43"));
  await restored("43");
  expect(window.location.search).toBe("?keep=1&conversation_id=43");
  await act(async () => runtime.threads.switchToNewThread());
  expect(window.location.search).toBe("?keep=1");
});

it("keeps successive Agent drafts distinct in the real thread runtime", async () => {
  window.history.replaceState({}, "", "/zh/newchat");
  mount();
  await waitFor(() => expect(chat.readOnly).toBe(false));
  const [firstAgent, secondAgent] = fixture.agents;
  await act(async () => {
    await chat.onAgentSelected?.(firstAgent);
  });
  const first = runtime.threads.mainItem.getState();
  expect(first.custom).toMatchObject({ agentId: 7 });

  await act(async () => {
    await chat.onBack?.();
  });
  expect(chat.selectedAgent).toBeNull();
  await act(async () => {
    await chat.onAgentSelected?.(secondAgent);
  });
  const second = runtime.threads.mainItem.getState();
  expect(second.id).not.toBe(first.id);
  expect(second.remoteId).not.toBe(first.remoteId);
  expect(second.custom).toMatchObject({ agentId: 8 });
  expect(chat.selectedAgent?.id).toBe("8");
  expect(chat.conversationId).toBeUndefined();
  expect(conversationService.getById).not.toHaveBeenCalled();
  expect(conversationService.getDetail).not.toHaveBeenCalled();
});

it.each([false, true])(
  "sets the automation entry for a new Agent draft and its follow-up only when requested (%s)",
  async (isAutomation) => {
    window.history.replaceState(
      {},
      "",
      isAutomation ? "/zh/newchat?entry=automation" : "/zh/newchat"
    );
    mount();
    await waitFor(() => expect(chat.readOnly).toBe(false));
    await act(async () => {
      await chat.onAgentSelected?.(fixture.agents[0]);
    });
    expect(runtime.threads.mainItem.getState().remoteId).toMatch(
      /^agent-draft:/
    );

    const run = vi.mocked(remoteChatModelAdapter.run);
    run.mockClear();
    const send = async (text: string) => {
      await act(async () => {
        runtime.thread.composer.setText(text);
        runtime.thread.composer.send();
      });
    };
    await send("Remind me every hour");
    expect(run).toHaveBeenCalledTimes(1);
    const custom = run.mock.calls[0][0].runConfig.custom as {
      automationEntry: boolean;
      onServerConversationId: (id: string, query: string) => void;
    };
    expect(custom.automationEntry).toBe(isAutomation);
    await act(async () => custom.onServerConversationId("61", ""));
    await waitFor(() => expect(chat.conversationId).toBe(61));

    await send("Yes");
    expect(run.mock.calls[1][0].runConfig.custom).toMatchObject({
      threadId: "61",
      automationEntry: isAutomation,
    });

    await act(async () => runtime.threads.switchToThread("42"));
    await restored("42");
    await send("Continue this conversation");
    expect(run.mock.calls[2][0].runConfig.custom).toMatchObject({
      threadId: "42",
      automationEntry: false,
    });
  }
);

it.each(["save", "follow-up", "switch"] as const)(
  "protects an uncommitted knowledge scope on tab return until %s",
  async (action) => {
    window.history.replaceState({}, "", "/zh/newchat");
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    vi.spyOn(conversationService, "getFirstSubmission").mockResolvedValue({
      conversation_id: 61,
      run_id: "run",
      status: action === "save" ? "failed" : "stopped",
      title: "First",
    });
    const get = vi.mocked(conversationService.getById);
    get.mockImplementation(async (id) =>
      id === "61" ? { ...detail(id), knowledge_scope: null } : detail(id)
    );
    mount();
    await waitFor(() => expect(chat.readOnly).toBe(false));
    await act(async () => {
      await chat.onAgentSelected?.(fixture.agents[0]);
    });
    const draft = detail("17").knowledge_scope!;
    await act(async () => chat.onKnowledgeScopeChange?.(draft));
    const send = async () => {
      await act(async () => {
        runtime.thread.composer.setText("Use selected knowledge");
        runtime.thread.composer.send();
      });
      return vi.mocked(remoteChatModelAdapter.run).mock.lastCall![0].runConfig
        .custom as {
        firstSubmission: ReturnType<
          typeof useFirstConversationSubmission
        >["handle"];
        onServerConversationId: (
          id: string,
          query: string,
          managed: boolean
        ) => void;
        onKnowledgeScopeResolved: (value: KnowledgeScopeResolution) => void;
        knowledgeScope: typeof draft;
      };
    };
    const first = await send();
    await act(async () => {
      const id = first.firstSubmission.begin("{}", "First");
      first.firstSubmission.acknowledged(id, "61", true, vi.fn());
      first.onServerConversationId("61", "First", true);
    });
    await waitFor(() => {
      expect(chat.conversationId).toBe(61);
      expect(chat.firstTurnPending).toBeUndefined();
      expect(chat.knowledgeScope).toEqual(draft);
    });
    const showTab = () =>
      act(async () => {
        document.dispatchEvent(new Event("visibilitychange"));
      });
    await showTab();
    expect(chat.knowledgeScope).toEqual(draft);

    if (action === "save") {
      vi.spyOn(conversationService, "updateKnowledgeScope").mockResolvedValue({
        desired_scope: draft,
        effective_preview: null,
        warnings: [],
      });
      await act(async () => chat.onKnowledgeScopeChange?.(draft));
    } else if (action === "follow-up") {
      const next = await send();
      expect(next.knowledgeScope).toEqual(draft);
      act(() =>
        next.onKnowledgeScopeResolved({
          warnings: [],
          effective: {
            local: {
              disabled: false,
              knowledge_ids: ["17"],
              display_names: ["Docs"],
            },
            aidp: { disabled: true, kds_ids: [], display_names: [] },
          },
        })
      );
    } else {
      await act(async () => runtime.threads.switchToThread("42"));
      await restored("42");
    }
    const current = action === "switch" ? "42" : "61";
    get.mockResolvedValueOnce({ ...detail(current), knowledge_scope: null });
    await showTab();
    await waitFor(() => expect(chat.knowledgeScope).toBeNull());
  }
);

it("refreshes visibility and invalidates a saved knowledge change before later restoration", async () => {
  const get = vi.mocked(conversationService.getById);
  const client = new QueryClient();
  mount(client);
  await restored("42");
  const before = get.mock.calls.length;
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  await act(async () => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
  expect(get).toHaveBeenCalledTimes(before + 1);
  const snapshots = () =>
    client
      .getQueryCache()
      .getAll()
      .filter((query) => query.queryKey[0] === "workbench-conversation-detail");
  expect(snapshots()).toHaveLength(1);
  vi.spyOn(conversationService, "updateKnowledgeScope").mockResolvedValue({
    effective_preview: null,
    warnings: [],
  } as never);
  await act(async () => {
    await chat.onKnowledgeScopeChange?.(null);
  });
  expect(conversationService.updateKnowledgeScope).toHaveBeenCalledWith(
    42,
    null
  );
  expect(get).toHaveBeenCalledTimes(before + 1);
  expect(snapshots()).toHaveLength(0);
});

it("isolates restored snapshots when the authenticated scope changes", async () => {
  const client = new QueryClient();
  const view = mount(client);
  await restored("42");
  fixture.user = { id: "other", tenantId: "other-tenant" };
  view.rerender(
    <QueryClientProvider client={client}>
      <StrictMode>
        <Home />
      </StrictMode>
    </QueryClientProvider>
  );
  await waitFor(() =>
    expect(conversationService.getById).toHaveBeenCalledTimes(2)
  );
  await restored("42");
  view.unmount();
  await act(async () => {});
  expect(
    client
      .getQueryCache()
      .getAll()
      .filter((query) => query.queryKey[0] === "workbench-conversation-detail")
  ).toHaveLength(0);
});

it("restores changed server knowledge instead of the old per-thread scope on re-entry", async () => {
  mount();
  await restored("42");
  await act(async () => {
    await runtime.threads.switchToThread("43");
  });
  await restored("43");
  const fresh = detail("42");
  fresh.knowledge_scope!.local.knowledge_ids = ["fresh-server-scope"];
  vi.mocked(conversationService.getById).mockResolvedValue(fresh);
  await act(async () => {
    await runtime.threads.switchToThread("42");
  });
  await waitFor(() =>
    expect(chat.knowledgeScope?.local.knowledge_ids).toEqual([
      "fresh-server-scope",
    ])
  );
  expect(chat.runtimeMetadata).toEqual({ key: "42" });
});

it("shares a failed detail read and retries after a page remount", async () => {
  const get = vi
    .mocked(conversationService.getById)
    .mockRejectedValue(new Error("offline"));
  const view = mount();
  await waitFor(() => expect(get).toHaveBeenCalledTimes(1));
  await act(async () => {});
  expect(get).toHaveBeenCalledTimes(1);
  expect(conversationService.getDetail).not.toHaveBeenCalled();
  view.unmount();
  get.mockImplementation(async (id) => detail(id));
  mount();
  await restored("42");
  expect(get).toHaveBeenCalledTimes(2);
});

it("restores messages after switching back while the first turn was still pending", async () => {
  window.history.replaceState({}, "", "/zh/newchat");
  let finish!: () => void;
  const completion = new Promise<void>((resolve) => {
    finish = resolve;
  });
  const pendingDetail: ApiConversationDetail = {
    ...detail("61"),
    message: [],
    first_turn_pending: true,
  };
  const completedDetail: ApiConversationDetail = {
    ...detail("61"),
    message: [
      {
        role: "user",
        message_id: 100,
        message_index: 0,
        message: "First question",
      },
      {
        role: "assistant",
        message_id: 101,
        message_index: 1,
        status: "completed",
        message: [{ type: "final_answer", content: "finished answer" }],
      },
    ] as ApiConversationDetail["message"],
  };
  let currentDetail = pendingDetail;
  vi.mocked(conversationService.getById).mockImplementation(async (id) =>
    id === "61" ? currentDetail : detail(id)
  );

  const run = vi.mocked(remoteChatModelAdapter.run);
  const originalRun = run.getMockImplementation();
  run.mockReset();
  run.mockImplementation(async function* (options) {
    const custom = (
      options as unknown as {
        runConfig: {
          custom: { onServerConversationId?: (...args: unknown[]) => void };
        };
      }
    ).runConfig.custom;
    custom.onServerConversationId?.("61", "First question", false);
    yield { content: [{ type: "text", text: "finished answer" }] };
    await completion;
  });

  const view = mount();
  try {
    await waitFor(() => expect(chat.readOnly).toBe(false));
    await act(async () => {
      await chat.onAgentSelected?.(fixture.agents[0] as never);
    });
    await waitFor(() =>
      expect(runtime.threads.mainItem.getState().custom).toMatchObject({
        agentId: 7,
      })
    );

    await act(async () => {
      runtime.thread.composer.setText("First question");
      runtime.thread.composer.send();
    });
    await waitFor(() => expect(chat.conversationId).toBe(61));
    await waitFor(() => expect(runtime.thread.getState().isRunning).toBe(true));

    await act(async () => {
      await runtime.threads.switchToThread("43");
    });
    await waitFor(() => expect(chat.conversationId).toBe(43));

    await act(async () => {
      await runtime.threads.switchToThread("61");
    });
    await waitFor(() => expect(chat.conversationId).toBe(61));

    // The pending turn finishes before the next detail poll observes it.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1200));
    });
    currentDetail = completedDetail;

    await waitFor(
      () => expect(runtime.thread.getState().messages.length).toBe(2),
      { timeout: 5000 }
    );
    expect(
      runtime.thread.getState().messages.map((message) => message.id)
    ).toEqual(["100", "101"]);
    expect(runtime.thread.getState().messages[1].content).toEqual([
      { type: "text", text: "finished answer", isFinalAnswer: true },
    ]);
  } finally {
    finish();
    view.unmount();
    if (originalRun) run.mockImplementation(originalRun);
  }
});
