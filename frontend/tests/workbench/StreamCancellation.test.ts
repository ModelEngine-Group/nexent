// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { beforeEach, expect, it, vi } from "vitest";
import { renderHook } from "@testing-library/react";
import type { AssistantRuntime, ChatModelRunOptions } from "@assistant-ui/react";
import { useConversationResume } from "@/hooks/chat/useConversationResume";
import {
  conversationSourcesRegistry,
  planRegistry,
  remoteChatModelAdapter,
  searchImagesRegistry,
} from "@/app/newchat/adapter/remote-chat-model-adapter";
import { getMessageSources } from "@/app/newchat/ui/message-sources";
import { ReadableStream } from "node:stream/web";
import { enqueueConversationPreferenceSave } from "@/lib/conversationModelDrafts";
import {
  RemoteConversationHistoryAdapter,
  restoreHistoricalPlan,
} from "@/app/newchat/adapter/conversation-thread-list-adapter";
import type { ApiConversationDetail } from "@/types/conversation";
import type { SourceAttributes } from "@/types/source";

const service = vi.hoisted(() => ({
  runAgent: vi.fn(),
  stop: vi.fn(),
  getFirstSubmission: vi.fn(),
  getById: vi.fn(),
}));
vi.mock("@/services/conversationService", () => ({
  CONVERSATION_PAGE_SIZE: 20,
  conversationService: service,
}));
vi.mock("@/lib/logger", () => ({
  default: { log: vi.fn(), warn: vi.fn(), error: vi.fn() },
}));
beforeEach(() => {
  planRegistry.set(null);
  service.runAgent.mockReset();
  service.stop.mockReset().mockResolvedValue(undefined);
  service.getFirstSubmission.mockReset();
  service.getById.mockReset().mockResolvedValue({});
});

it("preserves a restored stopped plan through an Execution follow-up", async () => {
  const plan = {
    title: "Release checks",
    steps: [
      { id: "check", title: "Verify deployment", status: "completed" as const },
    ],
  };
  planRegistry.set(plan);
  service.runAgent.mockImplementationOnce(async () =>
    new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          new TextEncoder().encode(
            'data: {"type":"final_answer","content":"EXEC-follow-up"}\n\n'
          )
        );
        controller.close();
      },
    }).getReader()
  );
  const result = await consume(
    options(new AbortController(), {
      threadId: "12",
      agentId: 7,
      enablePlan: false,
    })
  );
  expect(JSON.stringify(result)).toContain("EXEC-follow-up");
  expect(planRegistry.data).toEqual(plan);
});

it("clears the prior plan when navigating to a new or unrelated conversation", () => {
  const plan = {
    title: "Old plan",
    steps: [{ id: "old", title: "Old step", status: "completed" }],
  };
  planRegistry.set(plan);
  restoreHistoricalPlan();
  expect(planRegistry.data).toBeNull();
  planRegistry.set(plan);
  restoreHistoricalPlan("unrelated-thread");
  expect(planRegistry.data).toBeNull();
});

it("replaces a stopped plan when the next planning turn emits a new plan", async () => {
  planRegistry.set({
    title: "Old plan",
    steps: [{ id: "old", title: "Old step", status: "completed" }],
  });
  service.runAgent.mockImplementationOnce(async () =>
    new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          new TextEncoder().encode(
            `data: ${JSON.stringify({
              type: "plan",
              content: JSON.stringify({
                title: "New plan",
                steps: [{ id: "new", title: "New step", status: "pending" }],
              }),
            })}\n\n`
          )
        );
        controller.close();
      },
    }).getReader()
  );
  await consume(
    options(new AbortController(), {
      threadId: "12",
      agentId: 7,
      enablePlan: true,
    })
  );
  expect(planRegistry.data?.title).toBe("New plan");
  expect(planRegistry.data?.steps.map((step) => step.id)).toEqual(["new"]);
});

function options(
  controller: AbortController,
  custom: Record<string, unknown> = {}
) {
  return {
    messages: [
      {
        id: "question",
        role: "user",
        content: [{ type: "text", text: "hello" }],
      },
    ],
    abortSignal: controller.signal,
    context: {},
    runConfig: { custom },
    unstable_threadId: "local-a",
  } as unknown as ChatModelRunOptions;
}

async function consume(input: ChatModelRunOptions) {
  const result = remoteChatModelAdapter.run(input);
  if (Symbol.asyncIterator in result) {
    const chunks = [];
    for await (const chunk of result) chunks.push(chunk);
    return chunks;
  }
  return [await result];
}

it("UT-FE-WB-003 interleaved conversation streams retain only their own messages", async () => {
  const streams = new Map<
    number,
    ReadableStreamDefaultController<Uint8Array>
  >();
  service.runAgent.mockImplementation(async (body) =>
    new ReadableStream<Uint8Array>({
      start(controller) {
        streams.set(body.conversation_id, controller);
      },
    }).getReader()
  );
  const a = consume(
    options(new AbortController(), { threadId: "12", resume: true })
  );
  const b = consume(
    options(new AbortController(), { threadId: "13", resume: true })
  );
  const emit = (id: number, content: string) =>
    streams
      .get(id)!
      .enqueue(
        new TextEncoder().encode(
          `data: ${JSON.stringify({ type: "model_output", content })}\n\n`
        )
      );
  emit(12, "alpha-only");
  emit(13, "beta-only");
  streams.get(13)!.close();
  emit(12, "alpha-final");
  streams.get(12)!.close();
  const [resultA, resultB] = await Promise.all([a, b]);
  expect(JSON.stringify(resultA)).toContain("alpha-only");
  expect(JSON.stringify(resultA)).toContain("alpha-final");
  expect(JSON.stringify(resultA)).not.toContain("beta-only");
  expect(JSON.stringify(resultB)).toContain("beta-only");
  expect(JSON.stringify(resultB)).not.toContain("alpha-only");
  expect(service.runAgent).toHaveBeenCalledTimes(2);
});

it("UT-FE-WB-003 detaching before response headers never stops the background run", async () => {
  const controller = new AbortController();
  const stopped = vi.fn();
  service.runAgent.mockImplementation(
    async (_body, _signal, conversationId, _version, runId) => {
      controller.abort({ detach: true });
      conversationId("12");
      runId("run-a");
      return { type: "json", data: {} };
    }
  );
  await consume(options(controller, { onGenerationStopped: stopped }));
  expect(service.stop).not.toHaveBeenCalled();
  expect(stopped).not.toHaveBeenCalled();
});

it("UT-FE-WB-004 stopping before response headers stops only the assigned run once", async () => {
  const controller = new AbortController();
  const stopped = vi.fn();
  service.runAgent.mockImplementation(
    async (_body, _signal, conversationId, _version, runId) => {
      controller.abort();
      conversationId("12");
      runId("run-a");
      throw Object.assign(new Error("cancelled"), { name: "AbortError" });
    }
  );
  await consume(options(controller, { onGenerationStopped: stopped }));
  expect(service.stop).toHaveBeenCalledExactlyOnceWith(12);
  expect(stopped).toHaveBeenCalledExactlyOnceWith(12);
});

const firstSubmission = () => ({
  begin: () => "first-" + "b".repeat(32),
  acknowledged: vi.fn(),
  rejected: vi.fn(),
});

it.each(["before", "after"])(
  "stops an Agent first turn exactly once by run ID when cancelled %s acknowledgement",
  async (timing) => {
    const controller = new AbortController();
    const stopped = vi.fn();
    const run = "a".repeat(32);
    const submission = firstSubmission();
    service.runAgent.mockImplementation(async (...args) => {
      const [, signal, conversationId, , runId, , , begin] = args;
      begin("{}");
      if (timing === "before") controller.abort();
      expect(signal.aborted).toBe(false);
      conversationId("12", true);
      runId(run);
      if (timing === "after") controller.abort();
      return new ReadableStream<Uint8Array>().getReader();
    });
    await consume(
      options(controller, {
        agentId: 7,
        firstSubmission: submission,
        onGenerationStopped: stopped,
      })
    );
    expect(submission.acknowledged).toHaveBeenCalledExactlyOnceWith(
      submission.begin(),
      "12",
      true,
      expect.any(Function)
    );
    expect(service.stop).toHaveBeenCalledExactlyOnceWith(run);
    expect(stopped).toHaveBeenCalledExactlyOnceWith(12);
    expect(service.getFirstSubmission).not.toHaveBeenCalled();
  }
);

it.each([
  { entry: "agent", custom: { agentId: 7, firstSubmission: firstSubmission() } },
  { entry: "workbench", custom: { workbenchConfig: {}, firstSubmission: firstSubmission() } },
  { entry: "follow-up", custom: { workbenchConfig: {}, threadId: "12" } },
  { entry: "agent follow-up", custom: { agentId: 7, threadId: "12" } },
])("stops a $entry run while its response headers are still pending", async ({ entry, custom }) => {
  const controller = new AbortController();
  const run = "c".repeat(32);
  let key!: string;
  let release!: () => void;
  service.runAgent.mockImplementation(async (...args) => {
    key = args[7]("{}");
    await new Promise<void>((resolve) => {
      release = resolve;
      args[1].addEventListener("abort", release, { once: true });
    });
    throw new DOMException("Connection closed", "AbortError");
  });
  service.getFirstSubmission.mockResolvedValue({
    conversation_id: 12,
    run_id: run,
    status: "admitted",
  });
  const onRunRejected = vi.fn();
  const onRunStarted = vi.fn();
  const sending = consume(options(controller, { ...custom, onRunRejected, onRunStarted }));
  await vi.waitFor(() => expect(key).toBeDefined());
  controller.abort();
  try {
    await vi.waitFor(() => expect(service.stop).toHaveBeenCalledOnce());
    if (entry !== "agent") {
      expect(service.stop).toHaveBeenCalledWith(run, undefined, expect.any(AbortSignal));
    } else {
      expect(service.stop).toHaveBeenCalledWith(run);
    }
    expect(service.getFirstSubmission).toHaveBeenCalledExactlyOnceWith(key, expect.any(AbortSignal));
    expect(service.runAgent.mock.calls[0][1].aborted).toBe(true);
  } finally {
    release();
    await sending;
  }
  expect(service.runAgent).toHaveBeenCalledOnce();
  expect(service.stop).toHaveBeenCalledOnce();
  expect(onRunRejected).not.toHaveBeenCalled();
  if (entry === "agent follow-up") {
    expect(key).toMatch(/^turn-[a-f0-9]{32}$/);
    expect(onRunStarted).toHaveBeenCalledOnce();
  }
});

it("keeps an Agent follow-up when its run header wins the stop race", async () => {
  const controller = new AbortController();
  const onRunStarted = vi.fn();
  const onRunRejected = vi.fn();
  const run = "e".repeat(32);
  service.runAgent.mockImplementation(async (_body, signal, _id, _version, runId) => {
    controller.abort();
    expect(signal.aborted).toBe(false);
    runId(run);
    return new ReadableStream<Uint8Array>().getReader();
  });
  await consume(options(controller, { threadId: "12", agentId: 7, onRunStarted, onRunRejected }));
  expect(service.stop).toHaveBeenCalledExactlyOnceWith(run, undefined, expect.any(AbortSignal));
  expect(service.getFirstSubmission).not.toHaveBeenCalled();
  expect(onRunStarted).toHaveBeenCalledOnce();
  expect(onRunRejected).not.toHaveBeenCalled();
});

it.each(["failed", "admitted", "stale"])(
  "distinguishes an Agent follow-up rejection from an unconfirmed stop (%s)",
  async (status) => {
    const controller = new AbortController();
    const onRunRejected = vi.fn();
    const onStopUnconfirmed = vi.fn();
    const run = "b".repeat(32);
    service.runAgent.mockImplementation(async (_body, signal: AbortSignal) => {
      controller.abort();
      if (!signal.aborted) {
        await new Promise<void>((resolve) => signal.addEventListener("abort", () => resolve(), { once: true }));
      }
      throw new Error("connection lost");
    });
    service.getFirstSubmission.mockResolvedValue({
      conversation_id: status === "stale" ? 99 : 12,
      run_id: run,
      status: status === "stale" ? "admitted" : status,
    });
    service.stop.mockRejectedValue(new Error("stop failed"));
    await consume(options(controller, { threadId: "12", agentId: 7, onRunRejected, onStopUnconfirmed }));
    expect(service.stop).toHaveBeenCalledTimes(status === "admitted" ? 1 : 0);
    expect(onRunRejected).toHaveBeenCalledTimes(status === "failed" ? 1 : 0);
    expect(onStopUnconfirmed).toHaveBeenCalledTimes(status === "failed" ? 0 : 1);
  }
);

it("recovers the cancelled first run by receipt if its response was lost", async () => {
  const controller = new AbortController();
  const submission = firstSubmission();
  const run = "c".repeat(32);
  service.getFirstSubmission.mockResolvedValue({
    conversation_id: 12,
    run_id: run,
    status: "queued",
  });
  service.runAgent.mockImplementation(async (...args) => {
    args[7]("{}");
    controller.abort();
    throw new Error("connection lost");
  });
  await consume(
    options(controller, { agentId: 7, firstSubmission: submission })
  );
  expect(service.getFirstSubmission).toHaveBeenCalledExactlyOnceWith(
    submission.begin(),
    expect.any(AbortSignal)
  );
  expect(service.stop).toHaveBeenCalledExactlyOnceWith(run);
  expect(service.runAgent).toHaveBeenCalledOnce();
});

it.each([
  null,
  { conversation_id: 99, run_id: "a".repeat(32), status: "admitted" },
  { conversation_id: 12, run_id: "b".repeat(32), status: "stopped" },
])(
  "does not cancel another run on a missing, stale or terminal receipt (%j)",
  async (receipt) => {
    const controller = new AbortController();
    service.getFirstSubmission.mockResolvedValue(receipt);
    service.runAgent.mockImplementation(async (...args) => {
      args[7]("{}");
      args[2]("12", true);
      controller.abort();
      throw new Error("connection lost");
    });
    await consume(
      options(controller, { agentId: 7, firstSubmission: firstSubmission() })
    );
    expect(service.getFirstSubmission).toHaveBeenCalledTimes(receipt ? 1 : 4);
    expect(service.stop).not.toHaveBeenCalled();
    expect(service.runAgent).toHaveBeenCalledOnce();
  }
);

it("detaches a connecting first turn without asking the server to stop it", async () => {
  const controller = new AbortController();
  service.runAgent.mockImplementation(async (...args) => {
    args[7]("{}");
    controller.abort({ detach: true });
    expect(args[1].aborted).toBe(true);
    throw new DOMException("Detached", "AbortError");
  });
  await consume(
    options(controller, { agentId: 7, firstSubmission: firstSubmission() })
  );
  expect(service.stop).not.toHaveBeenCalled();
  expect(service.getFirstSubmission).not.toHaveBeenCalled();
});

it("UT-FE-WB-003 returning to a running conversation uses resume instead of starting a new run", async () => {
  service.runAgent.mockResolvedValue({
    type: "json",
    data: { status: "completed" },
  });
  await consume(
    options(new AbortController(), { threadId: "12", resume: true })
  );
  expect(service.runAgent).toHaveBeenCalledOnce();
  expect(service.runAgent.mock.calls[0][0]).toMatchObject({
    conversation_id: 12,
    is_resume: true,
  });
  expect(service.stop).not.toHaveBeenCalled();
});

it.each([
  { model: 3, field: "top_p", sends: true },
  { model: 2, field: "top_p", sends: false },
  { model: 2, field: "temperature", sends: true },
])("checks the latest pending save per model and field ($model, $field)", async ({ model, field, sends }) => {
  const error = new Error("temperature failed");
  const onRunRejected = vi.fn();
  const input = options(new AbortController(), { threadId: "12", onRunRejected });
  service.runAgent.mockResolvedValue({ type: "json", data: {} });
  let reject!: (error: Error) => void;
  const pending = new Promise<void>((_, fail) => { reject = fail; });
  const failed = enqueueConversationPreferenceSave(12, 2, ["temperature"], () => pending);
  const saved = enqueueConversationPreferenceSave(12, 2, [field], async () => {});
  const sending = consume({ ...input, context: { config: { modelName: String(model) } } });
  await new Promise((resolve) => setTimeout(resolve, 0));
  const sentBeforeFailure = service.runAgent.mock.calls.length;
  reject(error);
  await expect(failed).rejects.toBe(error);
  await saved;
  await sending;
  expect(sentBeforeFailure).toBe(model === 3 ? 1 : 0);
  expect(service.runAgent).toHaveBeenCalledTimes(sends ? 1 : 0);
  if (!sends) expect(onRunRejected).toHaveBeenCalledWith(error, input.messages[0]);
});

it.each([12, 99])("recovers only the stopped workbench submission after a lost response (%i)", async (conversationId) => {
  const controller = new AbortController();
  const run = "d".repeat(32);
  const custom = { threadId: "12", workbenchConfig: {} };
  let key: string | undefined;
  service.runAgent.mockImplementation(async (...args) => {
    key = args[7]?.("{}");
    controller.abort();
    throw new Error("connection lost");
  });
  const receipt = { conversation_id: conversationId, run_id: run };
  service.getFirstSubmission
    .mockResolvedValueOnce({ ...receipt, status: "queued" })
    .mockResolvedValue({ ...receipt, status: "admitted" });
  await consume(options(controller, custom));
  expect(key).toMatch(/^turn-[a-f0-9]{32}$/);
  expect(service.getFirstSubmission).toHaveBeenCalledWith(key, expect.any(AbortSignal));
  expect(service.getFirstSubmission).toHaveBeenCalledTimes(conversationId === 12 ? 2 : 1);
  if (conversationId === 12) expect(service.stop).toHaveBeenCalledExactlyOnceWith(run, undefined, expect.any(AbortSignal));
  else expect(service.stop).not.toHaveBeenCalled();
  expect(service.runAgent).toHaveBeenCalledOnce();
});

it.each([{ workbenchConfig: {} }, { agentId: 7 }])("does not look up or stop an existing run after a conflict (%j)", async (entry) => {
  const controller = new AbortController();
  service.runAgent.mockImplementation(async () => {
    controller.abort();
    throw new Error("agent_run_conflict");
  });
  const onMessageRejected = vi.fn();
  const onRunRejected = vi.fn();
  await consume(options(controller, { threadId: "12", ...entry, onMessageRejected, onRunRejected }));
  expect(onRunRejected).toHaveBeenCalledOnce();
  expect(onMessageRejected).toHaveBeenCalledTimes("workbenchConfig" in entry ? 1 : 0);
  expect(service.getFirstSubmission).not.toHaveBeenCalled();
  expect(service.stop).not.toHaveBeenCalled();
});

it("detaches a connecting Agent follow-up without rejecting or stopping it", async () => {
  const controller = new AbortController();
  const onRunRejected = vi.fn();
  service.runAgent.mockImplementation(async () => {
    controller.abort({ detach: true });
    throw new DOMException("Detached", "AbortError");
  });
  await consume(options(controller, { threadId: "12", agentId: 7, onRunRejected }));
  expect(onRunRejected).not.toHaveBeenCalled();
  expect(service.getFirstSubmission).not.toHaveBeenCalled();
  expect(service.stop).not.toHaveBeenCalled();
});

it.each([{ agentId: 7 }, { workbenchConfig: {} }])("waits for stop only in the same conversation (%j)", async (entry) => {
  const controller = new AbortController();
  const custom = { threadId: "42", ...entry };
  let finish!: () => void;
  service.getById.mockResolvedValueOnce({ streaming_message: { status: "streaming" } });
  service.stop.mockImplementation(() => new Promise<void>((resolve) => { finish = resolve; }));
  service.runAgent.mockImplementationOnce(async (_body, _signal, _id, _version, runId) => {
    controller.abort();
    runId("e".repeat(32));
    return new ReadableStream<Uint8Array>().getReader();
  }).mockResolvedValue({ type: "json", data: {} });
  const first = consume(options(controller, custom));
  await vi.waitFor(() => expect(service.stop).toHaveBeenCalledOnce());
  const next = consume({ ...options(new AbortController(), custom), unstable_threadId: "remounted" });
  await consume({ ...options(new AbortController(), { ...custom, threadId: "13" }), unstable_threadId: "local-b" });
  expect(service.runAgent.mock.calls.map(([body]) => body.conversation_id)).toEqual([42, 13]);
  expect(service.getById).not.toHaveBeenCalled();
  finish();
  await Promise.all([first, next]);
  expect(service.getById).toHaveBeenCalledTimes(2);
  expect(service.getById).toHaveBeenCalledWith("42", expect.objectContaining({ turnLimit: 1 }));
  expect(service.runAgent.mock.calls.map(([body]) => body.conversation_id)).toEqual([42, 13, 42]);
});

function stopOnAgentRunHeader(controller: AbortController) {
  service.runAgent.mockImplementationOnce(async (_body, _signal, _id, _version, runId) => {
    runId("f".repeat(32));
    controller.abort();
    return new ReadableStream<Uint8Array>().getReader();
  }).mockResolvedValue({ type: "json", data: {} });
}

it("checks a just-acknowledged stop only on the next Agent send", async () => {
  const controller = new AbortController();
  const custom = { threadId: "43", agentId: 7 };
  stopOnAgentRunHeader(controller);
  await consume(options(controller, custom));
  expect(service.getById).not.toHaveBeenCalled();
  service.getById.mockRejectedValueOnce(new Error("status unavailable"));
  await consume(options(new AbortController(), custom));
  await consume(options(new AbortController(), custom));
  expect(service.getById).toHaveBeenCalledOnce();
  expect(service.runAgent).toHaveBeenCalledTimes(3);
});

it("releases a queued Agent send when the stop request times out", async () => {
  const controller = new AbortController();
  const deadline = new AbortController();
  vi.spyOn(AbortSignal, "timeout").mockReturnValueOnce(deadline.signal);
  const onStopUnconfirmed = vi.fn();
  const custom = { threadId: "45", agentId: 7, onStopUnconfirmed };
  stopOnAgentRunHeader(controller);
  service.stop.mockImplementationOnce((_run, _generation, signal: AbortSignal) =>
    new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason)))
  );
  const first = consume(options(controller, custom));
  await vi.waitFor(() => expect(service.stop).toHaveBeenCalledOnce());
  expect(service.stop.mock.calls[0][2]).toBe(deadline.signal);
  const next = consume(options(new AbortController(), custom));
  deadline.abort();
  await Promise.all([first, next]);
  expect(onStopUnconfirmed).toHaveBeenCalledOnce();
  expect(service.getById).not.toHaveBeenCalled();
  expect(service.runAgent).toHaveBeenCalledTimes(2);
});

it.each([{ agentId: 7 }, { workbenchConfig: {} }])("restores only the unsent draft on cancellation (%j)", async (entry) => {
  const first = new AbortController();
  const next = new AbortController();
  const onRunRejected = vi.fn();
  const onMessageRejected = vi.fn();
  const resumedConversationIdsRef = { current: new Set<number>() };
  const onGenerationStopped = (id: number) => resumedConversationIdsRef.current.add(id);
  const custom = { threadId: "44", ...entry, onRunRejected, onMessageRejected, onGenerationStopped };
  stopOnAgentRunHeader(first);
  await consume(options(first, custom));
  expect(onRunRejected).not.toHaveBeenCalled();
  // The composer marks the next turn as running before it can submit.
  const loadDetail = vi.fn().mockResolvedValue({});
  const recovery = renderHook((isThreadRunning: boolean) => useConversationResume({
    runtime: {} as AssistantRuntime,
    activeConversationId: "44",
    activeThreadId: "local-a",
    ready: true,
    isThreadRunning,
    selectedAgent: null,
    chatMode: "execution",
    resumedConversationIdsRef,
    handleGenerationStopped: onGenerationStopped,
    loadDetail,
  }), { initialProps: true });
  service.getById.mockImplementationOnce(async () => { next.abort(); return {}; });
  const input = options(next, custom);
  await consume(input);
  recovery.rerender(false);
  recovery.unmount();
  expect(loadDetail).not.toHaveBeenCalled();
  expect(onRunRejected).toHaveBeenCalledExactlyOnceWith(expect.any(Error), input.messages[0]);
  if ("workbenchConfig" in entry) expect(onMessageRejected).toHaveBeenCalledExactlyOnceWith("hello");
  else expect(onMessageRejected).not.toHaveBeenCalled();
  expect(service.runAgent).toHaveBeenCalledOnce();
  expect(service.stop).toHaveBeenCalledOnce();
});

it("waits for the first Workbench stop after its delayed server ID replaces the local ID", async () => {
  const controller = new AbortController();
  const custom = { workbenchConfig: {}, firstSubmission: firstSubmission() };
  service.runAgent.mockImplementationOnce(async (...args) => {
    args[7]("{}");
    controller.abort();
    args[2]("71", true);
    args[4]("c".repeat(32));
    return new ReadableStream<Uint8Array>().getReader();
  }).mockResolvedValue({ type: "json", data: {} });
  await consume(options(controller, custom));
  expect(service.stop).toHaveBeenCalledExactlyOnceWith("c".repeat(32), undefined, expect.any(AbortSignal));
  expect(service.getById).not.toHaveBeenCalled();
  const followup = options(new AbortController(), { workbenchConfig: {}, threadId: "71" });
  await consume({ ...followup, unstable_threadId: "server-71" });
  expect(service.getById).toHaveBeenCalledExactlyOnceWith("71", expect.objectContaining({ turnLimit: 1 }));
  expect(service.runAgent).toHaveBeenCalledTimes(2);
});

it("releases subsequent workbench sends after stopping a stream without a run header", async () => {
  const controller = new AbortController();
  const custom = { threadId: "12", workbenchConfig: {}, onRunStarted: vi.fn() };
  let close!: () => void;
  service.runAgent.mockResolvedValueOnce(new ReadableStream<Uint8Array>({
    start(stream) { close = () => stream.close(); },
  }).getReader()).mockResolvedValueOnce({ type: "json", data: {} });
  service.getFirstSubmission.mockResolvedValue(null);
  const running = consume(options(controller, custom));
  await vi.waitFor(() => expect(custom.onRunStarted).toHaveBeenCalledOnce());
  controller.abort();
  close();
  await running;
  const next = consume(options(new AbortController(), custom));
  await vi.waitFor(() => expect(service.runAgent).toHaveBeenCalledTimes(2));
  await next;
  expect(service.stop).not.toHaveBeenCalled();
});

it("keeps the draft and skips the run if confirming the selected model fails", async () => {
  const error = new Error("selection failed");
  const confirmModelSelection = vi.fn().mockRejectedValue(error);
  const onRunRejected = vi.fn();
  const input = options(new AbortController(), {
    threadId: "12",
    confirmModelSelection,
    onRunRejected,
  });
  await consume({ ...input, context: { config: { modelName: "2" } } });
  expect(confirmModelSelection).toHaveBeenCalledExactlyOnceWith(12, 2);
  expect(onRunRejected).toHaveBeenCalledWith(error, input.messages[0]);
  expect(service.runAgent).not.toHaveBeenCalled();
});

it("SU-AC-07 does not revive removed controls from a stale ModelContext", async () => {
  service.runAgent.mockResolvedValue({
    type: "json",
    data: { status: "completed" },
  });
  const runOptions = {
    ...options(new AbortController(), { agentId: 7 }),
    context: {
      config: {
        modelName: "12",
        deepThinking: true,
        reasoningEffort: "medium",
      },
    },
  } as unknown as ChatModelRunOptions;

  await consume(runOptions);

  expect(service.runAgent.mock.calls[0][0]).toMatchObject({
    model_id: 12,
  });
  expect(service.runAgent.mock.calls[0][0]).not.toHaveProperty(
    "generation_config"
  );
});

const sourceHits = [
  {
    title: "same.pdf",
    filename: "same.pdf",
    text: "First hit",
    url: "",
    source_type: "file",
    search_type: "aidp_search",
    tool_sign: "j",
    cite_index: 1,
    published_date: "2026-10-14",
    score_details: {
      metadata: {
        count: 0,
        enabled: false,
        nested: { values: [0, false, "中文"] },
      },
      chunk_id: "first-hit",
    },
  },
  {
    title: "same.pdf",
    filename: "same.pdf",
    text: "Second hit",
    url: "",
    source_type: "file",
    search_type: "aidp_search",
    tool_sign: "j",
    cite_index: 2,
    published_date: "2026-10-13",
    score_details: {
      metadata: { count: 1, source: "business source" },
      chunk_id: "second-hit",
    },
  },
];
type SourceTestPart = SourceAttributes & {
  id?: string;
  mediaType?: string;
  type: string;
  url?: string;
  imageKey?: string;
  publishedDate?: string;
  searchContent?: SourceAttributes[];
};

it.each([true, false])(
  "retains per-hit source snapshots in streamed tool and answer projections (terminated=%s)",
  async (terminated) => {
    const events = [
      { type: "tool", content: "aidp_search", tool_call_id: "call-search" },
      {
        type: "search_content",
        content: JSON.stringify(sourceHits),
        tool_call_id: "call-search",
      },
    ];
    service.runAgent.mockImplementationOnce(async () =>
      new ReadableStream<Uint8Array>({
        start(controller) {
          const data =
            events
              .map((event) => `data: ${JSON.stringify(event)}`)
              .join("\n\n") + (terminated ? "\n\n" : "");
          controller.enqueue(new TextEncoder().encode(data));
          controller.close();
        },
      }).getReader()
    );
    const output = await consume(
      options(new AbortController(), { threadId: "12", agentId: 7 })
    );
    const parts = output.at(-1)?.content as unknown as SourceTestPart[];
    const sources = parts.filter((part) => part.type === "source");
    expect(sources.map((part) => part.sourceMetadata)).toEqual(
      sourceHits.map((hit) => hit.score_details.metadata)
    );
    expect(sources.map((part) => part.sourceReference?.chunk_id)).toEqual([
      "first-hit",
      "second-hit",
    ]);
    expect(sources.every((part) => part.searchType === "aidp_search")).toBe(
      true
    );
    expect(sources.map((part) => part.publishedDate)).toEqual([
      "2026-10-14",
      "2026-10-13",
    ]);
    const tool = parts.find((part) => part.type === "tool-call")!;
    expect(tool.searchContent?.map((part) => part.sourceMetadata)).toEqual(
      sourceHits.map((hit) => hit.score_details.metadata)
    );
  }
);

it.each([
  ["stopped", "cancelled", "", ""],
  ["failed", "error", "", ""],
  ["stopped", "cancelled", "final_answer", "Partial answer"],
  ["stopped", "cancelled", "text", "Legacy answer"],
])("restores %s history as %s with only visible content (%s)", async (status, reason, type, text) => {
  const detail = {
    conversation_id: "42",
    create_time: 0,
    message: [{
      role: "assistant",
      message_id: 5,
      status,
      message: [
        { type: "agent_new_run", content: "Run workspace: private path" },
        { type: "step_count", content: "1" },
        ...(type ? [{ type, content: text }] : []),
      ],
    }],
  } as ApiConversationDetail;
  const adapter = new RemoteConversationHistoryAdapter(
    () => "42",
    async () => ({ remoteId: "42", externalId: "42" }),
    async () => detail
  );
  const { messages } = await adapter.load();
  expect(messages).toHaveLength(1);
  expect(messages[0].message).toMatchObject({
    status: { type: "incomplete", reason },
    content: text ? [{ type: "text", text }] : [],
  });
});

it("restores per-hit snapshots into historical tool content and final source parts", async () => {
  const detail = {
    conversation_id: "42",
    create_time: 0,
    message: [
      {
        role: "assistant",
        message_id: 5,
        message: [
          { type: "tool", content: "aidp_search", tool_call_id: "call-search" },
          {
            type: "search_content_placeholder",
            content: JSON.stringify({ unit_id: 77 }),
            tool_call_id: "call-search",
          },
          { type: "final_answer", content: "Answer [[j1]][[j2]]" },
        ],
        search: sourceHits,
        searchByUnitId: { "77": sourceHits },
      },
    ],
  } as ApiConversationDetail;
  const adapter = new RemoteConversationHistoryAdapter(
    () => "42",
    async () => ({ remoteId: "42", externalId: "42" }),
    async () => detail
  );
  const history = await adapter.load();
  const parts = history.messages[0].message
    .content as unknown as SourceTestPart[];
  const sources = parts.filter((part) => part.type === "source");
  expect(sources).toHaveLength(2);
  expect(sources.map((part) => part.id)).toEqual([
    expect.any(String),
    expect.any(String),
  ]);
  expect(sources[0].id).not.toBe(sources[1].id);
  expect(sources[0].mediaType).toEqual(expect.any(String));
  expect(sources.map((part) => part.mediaType)).toEqual([
    "application/pdf",
    "application/pdf",
  ]);
  expect(new Set(sources.map((part) => part.id)).size).toBe(2);
  expect(sources.map((part) => part.sourceMetadata)).toEqual(
    sourceHits.map((hit) => hit.score_details.metadata)
  );
  expect(sources.map((part) => part.sourceReference?.chunk_id)).toEqual([
    "first-hit",
    "second-hit",
  ]);
  expect(sources.every((part) => part.searchType === "aidp_search")).toBe(true);
  expect(sources.map((part) => part.publishedDate)).toEqual([
    "2026-10-14",
    "2026-10-13",
  ]);
  expect(
    parts
      .find((part) => part.type === "tool-call")
      ?.searchContent?.map((part) => part.sourceMetadata)
  ).toEqual(sourceHits.map((hit) => hit.score_details.metadata));
});

it.each([true, false])(
  "preserves image source details from search with picture=%s",
  async (hasPicture) => {
    const url = "https://example.test/figure.png";
    const detail = {
      conversation_id: "42",
      create_time: 0,
      message: [
        {
          role: "assistant",
          message_id: 5,
          message: [
            { type: "final_answer", content: "![figure](/__aidp_image__/j1)" },
          ],
          search: [
            {
              ...sourceHits[0],
              text: JSON.stringify({ image_url: url, source_file: "same.pdf" }),
              download_url: "/files/original",
            },
          ],
          picture: hasPicture ? [url] : [],
        },
      ],
    } as ApiConversationDetail;
    const adapter = new RemoteConversationHistoryAdapter(
      () => "42",
      async () => ({ remoteId: "42", externalId: "42" }),
      async () => detail
    );
    const { messages } = await adapter.load();
    const { id, content } = messages[0].message;
    const parts = content as unknown as SourceTestPart[];
    const panel = getMessageSources(
      id,
      parts,
      conversationSourcesRegistry.get(id)
    );
    expect(panel.images).toEqual([
      expect.objectContaining({
        url,
        imageKey: "j1",
        downloadUrl: "/files/original",
        publishedDate: "2026-10-14",
        sourceMetadata: sourceHits[0].score_details.metadata,
      }),
    ]);
    expect(panel.sources).toHaveLength(0);
    expect(searchImagesRegistry.get(id)?.get("j1")?.url).toBe(url);

    detail.message[0].search = [];
    detail.message[0].picture = [];
    await adapter.load();
    expect(searchImagesRegistry.has(id)).toBe(false);
    expect(conversationSourcesRegistry.has(id)).toBe(false);
  }
);

it("restores stable source IDs without duplicating unnumbered hits in the panel", async () => {
  const detail = {
    conversation_id: "42",
    create_time: 0,
    message: [
      {
        role: "assistant",
        message_id: 6,
        message: [{ type: "final_answer", content: "Answer" }],
        search: [
          { source_type: "file", filename: "README" },
          { source_type: "url", url: "https://example.test/page" },
        ],
        picture: ["https://example.test/preview.png"],
      },
    ],
  } as ApiConversationDetail;
  const adapter = new RemoteConversationHistoryAdapter(
    () => "42",
    async () => ({ remoteId: "42", externalId: "42" }),
    async () => detail
  );
  const readIds = async () => {
    const { messages } = await adapter.load();
    const { id, content } = messages[0].message;
    const parts = content as unknown as SourceTestPart[];
    const sources = parts.filter((part) => part.type === "source");
    expect(sources[0]).toMatchObject({
      sourceType: "document",
      mediaType: "application/octet-stream",
    });
    const panel = getMessageSources(
      id,
      parts,
      conversationSourcesRegistry.get(id)
    );
    expect(panel.sources).toHaveLength(2);
    expect(panel.images).toHaveLength(1);
    return sources.map((part) => part.id);
  };
  const ids = await readIds();
  expect(ids).toHaveLength(3);
  expect(new Set(ids).size).toBe(3);
  expect(await readIds()).toEqual(ids);
});

it("keeps image metadata attached to its URL when picture events arrive out of order", async () => {
  const images = sourceHits.map((hit, index) => ({
    ...hit,
    url: `https://aidp.example/images/${index}.png`,
    image_key: `j${index + 1}`,
    score_details: { ...hit.score_details, chunk_type: "image" },
  }));
  const events = [
    { type: "search_content", content: JSON.stringify(images) },
    {
      type: "picture_web",
      content: JSON.stringify({
        images_url: images.map((hit) => hit.url).reverse(),
      }),
    },
  ];
  service.runAgent.mockImplementationOnce(async () =>
    new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          new TextEncoder().encode(
            events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join("")
          )
        );
        controller.close();
      },
    }).getReader()
  );
  const output = await consume(
    options(new AbortController(), { threadId: "12", agentId: 7 })
  );
  const parts = output.at(-1)?.content as unknown as SourceTestPart[];
  const sources = parts.filter((part) => part.type === "source");
  expect(
    sources.map((part) => [part.url, part.imageKey, part.sourceMetadata])
  ).toEqual(
    [...images]
      .reverse()
      .map((hit) => [hit.url, hit.image_key, hit.score_details.metadata])
  );
});

it.each([true, false])(
  "restores search thumbnails from history with picture_web=%s",
  async (hasPictureUnit) => {
    const thumbnail = "https://example.test/search-thumbnail.png";
    const inline = "https://example.test/inline.png";
    const markerImage = "https://aidp.example/images/0.png";
    const images = [markerImage, thumbnail, inline];
    const answer = [
      `Answer with ![inline](${inline}) and ![AIDP image](/__aidp_image__/j1)`,
      "[A link to another marker](/__aidp_image__/j2)",
    ].join("\n\n");
    const detail = {
      conversation_id: "42",
      create_time: 0,
      message: [
        {
          role: "assistant",
          message_id: 5,
          message: [
            ...(hasPictureUnit
              ? [
                  {
                    type: "picture_web",
                    content: JSON.stringify({ images_url: images }),
                  },
                ]
              : []),
            { type: "final_answer", content: answer },
          ],
          picture: images,
        },
      ],
    } as ApiConversationDetail;
    const adapter = new RemoteConversationHistoryAdapter(
      () => "42",
      async () => ({ remoteId: "42", externalId: "42" }),
      async () => detail
    );

    const { messages } = await adapter.load();
    const parts = messages[0].message.content;

    expect(parts.slice(0, 2)).toEqual([
      expect.objectContaining({ type: "text", text: answer }),
      { type: "image", image: thumbnail },
    ]);
    expect(parts.filter((part) => part.type === "image")).toHaveLength(1);
    expect(parts.filter((part) => part.type === "source")).toEqual([
      expect.objectContaining({ url: markerImage, imageKey: "j1" }),
      expect.objectContaining({ url: thumbnail, imageKey: "j2" }),
      expect.objectContaining({ url: inline }),
    ]);
  }
);

it.each(["picture_web", "picture", "search"])(
  "restores only the images selected by %s in a knowledge-base history",
  async (channel) => {
    const urls = [
      "https://example.test/important.png",
      "https://example.test/filtered-logo.png",
    ];
    const detail = {
      conversation_id: "42",
      create_time: 0,
      message: [
        {
          role: "assistant",
          message_id: 5,
          message: [
            ...(channel === "picture_web"
              ? [
                  {
                    type: "picture_web",
                    content: JSON.stringify({ images_url: [urls[0]] }),
                  },
                ]
              : []),
            { type: "final_answer", content: "Answer" },
          ],
          picture: channel === "picture" ? [urls[0]] : [],
          search: sourceHits.map((hit, index) => ({
            ...hit,
            search_type: "knowledge_base_search",
            text: JSON.stringify({ image_url: urls[index] }),
          })),
        },
      ],
    } as ApiConversationDetail;
    const adapter = new RemoteConversationHistoryAdapter(
      () => "42",
      async () => ({ remoteId: "42", externalId: "42" }),
      async () => detail
    );
    const { messages } = await adapter.load();
    const { id, content } = messages[0].message;
    const expected = channel === "search" ? urls : [urls[0]];
    expect(content.filter((part) => part.type === "image")).toEqual(
      expected.map((image) => ({ type: "image", image }))
    );
    expect(conversationSourcesRegistry.get(id)?.map((hit) => hit.url)).toEqual(
      expected
    );
  }
);

it.each([
  ["ind_aidp_search", "l", "picture"],
  ["ind_aidp_search", "l", "search"],
  ["ind_aidp_search", "l", "no proxy"],
  ["rag", "q", "picture"],
  ["rag", "q", "no proxy"],
])(
  "restores only proxied thumbnails for %s (%s) with %s",
  async (searchType, toolSign, channel) => {
    const url = "/api/ind-aidp/images/mock-signed-reference";
    const raw = "https://example.test/md_image/figure.png";
    const detail = {
      conversation_id: "42",
      create_time: 0,
      message: [
        {
          role: "assistant",
          message_id: 5,
          message: [
            { type: "final_answer", content: "Answer without an image marker" },
          ],
          search: [
            {
              ...sourceHits[0],
              search_type: searchType,
              tool_sign: toolSign,
              url: channel === "search" ? url : raw,
              score_details: { chunk_type: "image", file_url: raw },
            },
          ],
          picture: channel === "picture" ? [url] : [],
        },
      ],
    } as ApiConversationDetail;
    const adapter = new RemoteConversationHistoryAdapter(
      () => "42",
      async () => ({ remoteId: "42", externalId: "42" }),
      async () => detail
    );

    const { messages } = await adapter.load();
    const { id, content } = messages[0].message;
    if (channel === "no proxy") {
      expect(content).toEqual([expect.objectContaining({ type: "text" })]);
      expect(conversationSourcesRegistry.has(id)).toBe(false);
      expect(searchImagesRegistry.has(id)).toBe(false);
      return;
    }
    expect(content).toEqual([
      expect.objectContaining({
        type: "text",
        text: "Answer without an image marker",
      }),
      { type: "data", name: "ind-aidp-thumbnail", data: url },
      expect.objectContaining({ type: "source", isImage: true, url }),
    ]);
  }
);

it("restores separate image hits with the same URL and different metadata", async () => {
  const imageUrl = "https://aidp.example/images/shared.png";
  const images = sourceHits.map((hit, index) => ({
    ...hit,
    url: imageUrl,
    image_key: `j${index + 1}`,
    score_details: { ...hit.score_details, chunk_type: "image" },
  }));
  const detail = {
    conversation_id: "42",
    create_time: 0,
    message: [
      {
        role: "assistant",
        message_id: 5,
        message: [
          {
            type: "picture_web",
            content: JSON.stringify({ images_url: [imageUrl] }),
          },
        ],
        search: images,
        picture: [imageUrl],
      },
    ],
  } as ApiConversationDetail;
  const adapter = new RemoteConversationHistoryAdapter(
    () => "42",
    async () => ({ remoteId: "42", externalId: "42" }),
    async () => detail
  );
  const history = await adapter.load();
  const parts = history.messages[0].message
    .content as unknown as SourceTestPart[];
  const ids = parts
    .filter((part) => part.type === "source")
    .map((part) => part.id);
  expect(new Set(ids).size).toBe(2);
  expect(
    parts
      .filter((part) => part.type === "source")
      .map((part) => [part.imageKey, part.sourceMetadata])
  ).toEqual(images.map((hit) => [hit.image_key, hit.score_details.metadata]));
  const imageSources = parts.filter((part) => part.type === "source");
  expect(new Set(imageSources.map((part) => part.id)).size).toBe(2);
  expect(parts.filter((part) => part.type === "image")).toEqual([
    { type: "image", image: imageUrl },
  ]);
});
