// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { beforeEach, expect, it, vi } from "vitest";
import { ReadableStream } from "node:stream/web";
import type { ChatModelRunOptions } from "@assistant-ui/react";
import { remoteChatModelAdapter } from "@/app/newchat/adapter/remote-chat-model-adapter";
import { createPlanStore } from "@/lib/planStore";
import { restoreHistoricalPlan } from "@/app/newchat/adapter/conversation-thread-list-adapter";

const service = vi.hoisted(() => ({ runAgent: vi.fn() }));
vi.mock("@/services/conversationService", () => ({
  conversationService: service,
}));
vi.mock("@/lib/logger", () => ({
  default: { log: vi.fn(), warn: vi.fn(), error: vi.fn() },
}));
beforeEach(() => service.runAgent.mockReset());

function options(planStore: ReturnType<typeof createPlanStore>) {
  return {
    messages: [
      {
        id: "question",
        role: "user",
        content: [{ type: "text", text: "Coordinate" }],
      },
    ],
    abortSignal: new AbortController().signal,
    context: {},
    unstable_threadId: "local",
    runConfig: {
      custom: { threadId: "12", agentId: 7, enablePlan: true, planStore },
    },
  } as unknown as ChatModelRunOptions;
}
function wire(title: string) {
  return new TextEncoder().encode(
    [
      {
        type: "plan",
        content: JSON.stringify({
          title,
          steps: [{ id: "same", title: "Output", status: "pending" }],
        }),
      },
      { type: "final_answer", content: title },
    ]
      .map((value) => `data: ${JSON.stringify(value)}\n\n`)
      .join("")
  );
}
async function consume(input: ChatModelRunOptions) {
  const result = remoteChatModelAdapter.run(input);
  if (Symbol.asyncIterator in result)
    for await (const chunk of result) {
      if (!chunk) throw new Error("Empty adapter result");
    }
}

it.each([
  undefined,
  "draft-thread",
  "agent-draft:7:local",
  "workbench-draft:local",
])(
  "keeps delayed SSE plan and progress after placeholder %s receives its server ID",
  async (placeholder) => {
    let controller: ReadableStreamDefaultController<Uint8Array>;
    service.runAgent.mockImplementation(async () =>
      new ReadableStream<Uint8Array>({
        start(value) {
          controller = value;
        },
      }).getReader()
    );
    const store = createPlanStore();
    restoreHistoricalPlan(placeholder, store, "draft-thread");
    const active = consume(options(store));
    await vi.waitFor(() => expect(service.runAgent).toHaveBeenCalledTimes(1));
    restoreHistoricalPlan("12", store, "draft-thread");
    const rows = [
      {
        type: "plan",
        content: JSON.stringify({
          title: "Delayed live plan",
          steps: [{ id: "a", title: "A", status: "in_progress" }],
        }),
      },
      {
        type: "plan_step_update",
        content: JSON.stringify({ step_id: "a", status: "completed" }),
      },
      { type: "final_answer", content: "done" },
    ];
    controller!.enqueue(
      new TextEncoder().encode(
        rows.map((row) => `data: ${JSON.stringify(row)}\n\n`).join("")
      )
    );
    controller!.close();
    await active;
    expect(store.data?.title).toBe("Delayed live plan");
    expect(store.data?.steps[0].status).toBe("completed");
    restoreHistoricalPlan();
  }
);

it("interleaved adapters update only their bound runtime plan store", async () => {
  const controllers: ReadableStreamDefaultController<Uint8Array>[] = [];
  service.runAgent.mockImplementation(async () =>
    new ReadableStream<Uint8Array>({
      start(controller) {
        controllers.push(controller);
      },
    }).getReader()
  );
  const left = createPlanStore(),
    right = createPlanStore();
  const a = consume(options(left)),
    b = consume(options(right));
  await vi.waitFor(() => expect(controllers).toHaveLength(2));
  controllers[1].enqueue(wire("Right"));
  controllers[1].close();
  await b;
  controllers[0].enqueue(wire("Left"));
  controllers[0].close();
  await a;
  expect(left.data?.title).toBe("Left");
  expect(right.data?.title).toBe("Right");
});

it("late plan events from a previous run cannot replace the current run", async () => {
  const controllers: ReadableStreamDefaultController<Uint8Array>[] = [];
  service.runAgent.mockImplementation(async () =>
    new ReadableStream<Uint8Array>({
      start(controller) {
        controllers.push(controller);
      },
    }).getReader()
  );
  const store = createPlanStore();
  const old = consume(options(store));
  await vi.waitFor(() => expect(controllers).toHaveLength(1));
  const current = consume(options(store));
  await vi.waitFor(() => expect(controllers).toHaveLength(2));
  controllers[1].enqueue(wire("Current"));
  controllers[1].close();
  await current;
  controllers[0].enqueue(wire("Late old"));
  controllers[0].close();
  await old;
  expect(store.data?.title).toBe("Current");
});

it("consumes Jiuwen native plan progress through the same scoped store", async () => {
  const store = createPlanStore();
  const rows = [
    {
      type: "plan",
      content: JSON.stringify({
        title: "Jiuwen",
        steps: [
          { id: "a", title: "Input", status: "in_progress" },
          { id: "b", title: "Report", status: "pending" },
        ],
      }),
    },
    {
      type: "plan_step_update",
      content: JSON.stringify({ step_id: "a", status: "completed" }),
    },
    {
      type: "plan_step_update",
      content: JSON.stringify({ step_id: "b", status: "in_progress" }),
    },
    { type: "final_answer", content: "Actual progress retained" },
  ];
  const bytes = new TextEncoder().encode(
    rows
      .map(
        (row, index) =>
          `data: ${JSON.stringify({
            ...row,
            runtime_mode: "native_agent",
            agent_core: "jiuwen",
            turn_id: "jiuwen-run",
            sequence: index + 1,
          })}\n\n`
      )
      .join("")
  );
  service.runAgent.mockImplementation(async () =>
    new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(bytes);
        controller.close();
      },
    }).getReader()
  );
  await consume(options(store));
  expect(store.data?.title).toBe("Jiuwen");
  expect(store.data?.steps.map((step) => step.status)).toEqual([
    "completed",
    "in_progress",
  ]);
});

it("a rejected request leaves the active plan stream current", async () => {
  let controller: ReadableStreamDefaultController<Uint8Array>;
  service.runAgent
    .mockImplementationOnce(async () =>
      new ReadableStream<Uint8Array>({
        start(value) {
          controller = value;
        },
      }).getReader()
    )
    .mockRejectedValueOnce(new Error("agent_run_conflict"));
  const store = createPlanStore();
  const active = consume(options(store));
  await vi.waitFor(() => expect(service.runAgent).toHaveBeenCalledTimes(1));
  await expect(consume(options(store))).rejects.toThrow("agent_run_conflict");
  controller!.enqueue(wire("Still running"));
  controller!.close();
  await active;
  expect(store.data?.title).toBe("Still running");
});

it("a late accepted response cannot reclaim a newer accepted stream", async () => {
  let resolveOld: (reader: ReadableStreamDefaultReader<Uint8Array>) => void;
  let currentController: ReadableStreamDefaultController<Uint8Array>;
  service.runAgent
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveOld = resolve;
        })
    )
    .mockImplementationOnce(async () =>
      new ReadableStream<Uint8Array>({
        start(value) {
          currentController = value;
        },
      }).getReader()
    );
  const store = createPlanStore();
  const old = consume(options(store));
  await vi.waitFor(() => expect(service.runAgent).toHaveBeenCalledTimes(1));
  const current = consume(options(store));
  await vi.waitFor(() => expect(service.runAgent).toHaveBeenCalledTimes(2));
  currentController!.enqueue(wire("Newer accepted"));
  currentController!.close();
  await current;
  resolveOld!(
    new ReadableStream<Uint8Array>({
      start(value) {
        value.enqueue(wire("Late acceptance"));
        value.close();
      },
    }).getReader()
  );
  await old;
  expect(store.data?.title).toBe("Newer accepted");
});

it.each([
  {
    workbenchConfig: {
      schema_version: 4,
      mode: "generic_chat",
      agent_mounts: [],
      skill_mounts: [],
    },
  },
  {
    workbenchConfig: {
      schema_version: 4,
      mode: "generic_chat",
      agent_mounts: [],
      skill_mounts: [],
    },
    resume: true,
    resumeMessageId: 9,
  },
  { runtimeMode: "nl2agent" },
  { runtimeMode: "nl2skill" },
])("does not inherit plan permission for entry %j", async (entry) => {
  service.runAgent.mockResolvedValue(
    new ReadableStream<Uint8Array>({
      start(controller) {
        controller.close();
      },
    }).getReader()
  );
  const input = options(createPlanStore());
  await consume({
    ...input,
    runConfig: { custom: { ...input.runConfig?.custom, ...entry } },
  });
  expect(service.runAgent.mock.calls[0][0].enable_plan).toBe(false);
});
