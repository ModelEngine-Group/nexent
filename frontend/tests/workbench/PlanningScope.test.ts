// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, it } from "vitest";
import { createPlanStore, getRuntimePlanStore } from "@/lib/planStore";
import { restoreHistoricalPlan } from "@/app/newchat/adapter/conversation-thread-list-adapter";

it.each([
  undefined,
  "draft-thread",
  "agent-draft:7:local",
  "workbench-draft:local",
])(
  "preserves a draft thread stream from placeholder %s when its server ID is bound",
  (placeholder) => {
    const store = createPlanStore();
    restoreHistoricalPlan(placeholder, store, "draft-thread");
    const stream = store.activate();
    store.set({
      title: "Live",
      steps: [{ id: "a", title: "A", status: "pending" }],
    });
    restoreHistoricalPlan("42", store, "draft-thread");
    expect(store.isCurrent(stream)).toBe(true);
    expect(store.data?.title).toBe("Live");
    store.updateStep("a", "completed");
    expect(store.data?.steps[0].status).toBe("completed");
    restoreHistoricalPlan();
  }
);

it("still invalidates a stream when the local thread or bound conversation changes", () => {
  const store = createPlanStore();
  restoreHistoricalPlan(undefined, store, "first");
  const old = store.activate();
  restoreHistoricalPlan("42", store, "second");
  expect(store.isCurrent(old)).toBe(false);
  const next = store.activate();
  restoreHistoricalPlan("43", store, "second");
  expect(store.isCurrent(next)).toBe(false);
  restoreHistoricalPlan();
});

it("preserves the workbench fallback stream when the same draft receives its server ID", async () => {
  const { planRegistry } =
    await import("@/app/newchat/adapter/remote-chat-model-adapter");
  restoreHistoricalPlan(undefined, undefined, "workbench-draft");
  const stream = planRegistry.activate();
  restoreHistoricalPlan("99", undefined, "workbench-draft");
  expect(planRegistry.isCurrent(stream)).toBe(true);
  restoreHistoricalPlan();
});

it("isolates identical step IDs between runtimes and local threads", () => {
  const left = {},
    right = {};
  const a = getRuntimePlanStore(left, "main"),
    b = getRuntimePlanStore(right, "main"),
    c = getRuntimePlanStore(left, "other");
  expect(getRuntimePlanStore(left, "main")).toBe(a);
  const plan = {
    title: "A",
    steps: [{ id: "same", title: "Output", status: "pending" }],
  };
  a.set(plan);
  b.set({ ...plan, title: "B" });
  c.set({ ...plan, title: "C" });
  a.updateStep("same", "completed");
  expect(a.data?.steps[0].status).toBe("completed");
  expect(b.data?.steps[0].status).toBe("pending");
  expect(c.data?.steps[0].status).toBe("pending");
  expect(plan.steps[0].status).toBe("pending");
});

it("new run generation invalidates late events without clearing the displayed stopped plan", () => {
  const store = createPlanStore();
  store.set({ title: "Stopped", steps: [] });
  const old = store.activate();
  const current = store.activate();
  expect(store.isCurrent(old)).toBe(false);
  expect(store.isCurrent(current)).toBe(true);
  expect(store.data?.title).toBe("Stopped");
});

it("history restoration targets only its bound runtime store and invalidates old stream generation", () => {
  const left = createPlanStore(),
    right = createPlanStore();
  right.set({ title: "Right", steps: [] });
  const old = left.activate();
  restoreHistoricalPlan("unloaded-conversation", left);
  expect(left.isCurrent(old)).toBe(false);
  expect(left.data).toBeNull();
  expect(right.data?.title).toBe("Right");
  restoreHistoricalPlan();
});

it("binds the composer AUI bridge to the same runtime and local thread store", async () => {
  const React = await import("react");
  const { render, screen, act } = await import("@testing-library/react");
  const { AssistantRuntimeProvider, useLocalRuntime, useAui, useAuiState } =
    await import("@assistant-ui/react");
  let boundStore: ReturnType<typeof createPlanStore>;
  function Probe() {
    const aui = useAui();
    const runtime = aui.threads().__internal_getAssistantRuntime!();
    const thread = useAuiState((state) => state.threads.mainThreadId);
    const store = getRuntimePlanStore(runtime, thread);
    expect(store).toBe(boundStore);
    const value = React.useSyncExternalStore(
      store.subscribe,
      () => store.data,
      () => null
    );
    return React.createElement("output", null, value?.title ?? "Empty");
  }
  function Harness() {
    const runtime = useLocalRuntime({ run: async function* () {} });
    boundStore = getRuntimePlanStore(
      runtime,
      runtime.threads.getState().mainThreadId
    );
    return React.createElement(
      AssistantRuntimeProvider,
      { runtime },
      React.createElement(Probe)
    );
  }
  render(React.createElement(Harness));
  act(() => boundStore.set({ title: "Owned plan", steps: [] }));
  expect(screen.getByText("Owned plan")).toBeInTheDocument();
});

it("restores a paged plan to its bound runtime without overwriting the global fallback", async () => {
  const { RemoteConversationHistoryAdapter } =
    await import("@/app/newchat/adapter/conversation-thread-list-adapter");
  const { planRegistry } =
    await import("@/app/newchat/adapter/remote-chat-model-adapter");
  const store = createPlanStore();
  const detail = {
    conversation_id: "paged-plan-scope",
    create_time: 0,
    next_cursor: "older-page",
    message: [
      {
        role: "assistant",
        message_id: 100,
        status: "completed",
        message: [
          {
            type: "plan",
            content: JSON.stringify({
              title: "Paged plan",
              steps: [
                {
                  id: "a",
                  title: "Review",
                  description: "Review supplied facts",
                  status: "pending",
                },
              ],
            }),
          },
        ],
      },
    ],
  } as unknown as import("@/types/conversation").ApiConversationDetail;
  restoreHistoricalPlan("paged-plan-scope", store);
  planRegistry.set({ title: "Global fallback", steps: [] });
  try {
    const adapter = new RemoteConversationHistoryAdapter(
      () => "paged-plan-scope",
      async () => ({ remoteId: "paged-plan-scope", externalId: undefined }),
      async () => detail
    );
    await adapter.load();
    expect(adapter.nextCursor).toBe("older-page");
    expect(store.data?.title).toBe("Paged plan");
    expect(planRegistry.data?.title).toBe("Global fallback");
  } finally {
    restoreHistoricalPlan();
  }
});
