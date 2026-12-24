// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, it, vi } from "vitest";
import { ReadableStream } from "node:stream/web";
import i18next from "i18next";
import type { ApiConversationDetail } from "@/types/conversation";
import type { ChatModelRunOptions } from "@assistant-ui/react";
import { remoteChatModelAdapter } from "@/app/newchat/adapter/remote-chat-model-adapter";
import { RemoteConversationHistoryAdapter } from "@/app/newchat/adapter/conversation-thread-list-adapter";
import zh from "../../public/locales/zh/common.json";

const api = vi.hoisted(() => ({ runAgent: vi.fn(), stop: vi.fn(), getById: vi.fn() }));
vi.mock("@/services/conversationService", () => ({
  CONVERSATION_PAGE_SIZE: 20,
  conversationService: api,
}));
vi.mock("@/lib/logger", () => ({
  default: { log: vi.fn(), warn: vi.fn(), error: vi.fn() },
}));

function options(
  id = "12",
  custom: Record<string, unknown> = {}
): ChatModelRunOptions {
  return {
    messages: [
      {
        id: "user",
        role: "user",
        content: [{ type: "text", text: "execute" }],
      },
    ],
    abortSignal: new AbortController().signal,
    context: {},
    runConfig: { custom: { threadId: id, ...custom } },
    unstable_threadId: `local-${id}`,
  } as unknown as ChatModelRunOptions;
}

async function collectResults(
  events: object[],
  runOptions = options(),
  terminateLastEvent = true
) {
  api.runAgent.mockResolvedValueOnce(
    new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(
          new TextEncoder().encode(
            events.map((e) => `data: ${JSON.stringify(e)}`).join("\n\n") +
              (terminateLastEvent ? "\n\n" : "")
          )
        );
        c.close();
      },
    }).getReader()
  );
  const generator = remoteChatModelAdapter.run(runOptions);
  const results = [];
  if (Symbol.asyncIterator in generator)
    for await (const result of generator) results.push(result);
  return results;
}

async function run(events: object[], runOptions = options()) {
  return (await collectResults(events, runOptions)).at(-1)!;
}

it("keeps each accepted compression result after later attempts", async () => {
  const summaryEvent = (data: object) => ({
    type: "history_summary",
    content: JSON.stringify(data),
  });
  const accepted = [
    {
      status: "accepted",
      summary: "First summary",
      history_tokens_before: 16000,
      history_tokens_after: 4000,
    },
    {
      status: "accepted",
      summary: "Second summary",
      history_tokens_before: 12000,
      history_tokens_after: 2400,
    },
  ];

  const result = await run([
    summaryEvent({ status: "compacting" }),
    summaryEvent(accepted[0]),
    summaryEvent({ status: "compacting" }),
    summaryEvent({ status: "idle" }),
    summaryEvent(accepted[1]),
    { type: "history_summary", content: "null" },
    { status: "completed" },
  ]);

  expect(result.content?.filter((part) => part.type === "data")).toEqual(
    accepted.map((data) => ({ type: "data", name: "history-summary", data }))
  );
});

const failedToolEvents = [
  {
    type: "tool",
    content: "{}",
    tool_name: "verify",
    tool_call_id: "verify-1",
  },
  {
    type: "execution_logs",
    content: "candidate assessments incomplete",
    tool_call_id: "verify-1",
    is_error: true,
  },
];

it("keeps the run active after a failed tool and completes when the run recovers", async () => {
  const results = await collectResults([
    ...failedToolEvents,
    { type: "warning", content: "Retrying the step" },
    { type: "final_answer", content: "done" },
    { status: "completed" },
  ]);
  expect(
    results.slice(0, -1).every((result) => result.status?.type === "running")
  ).toBe(true);
  expect(results.at(-1)?.status).toMatchObject({ type: "complete" });
  expect(
    results.at(-1)?.content?.find((part) => part.type === "tool-call")
  ).toMatchObject({ isError: true });
});

it("does not infer a run failure from a tool result in a legacy stream or history", async () => {
  expect((await run(failedToolEvents)).status).toMatchObject({
    type: "complete",
  });
  const adapter = new RemoteConversationHistoryAdapter(
    () => "12",
    async () => ({ remoteId: "12" }),
    async () =>
      ({
        conversation_id: 12,
        message: [
          {
            role: "assistant",
            message_id: 2,
            message: failedToolEvents,
          },
        ],
      }) as any
  );
  const repository = await adapter.load();
  const message = repository.messages.at(-1)?.message;
  expect(message?.status).toMatchObject({ type: "complete" });
  expect(
    message?.content.find((part) => part.type === "tool-call")
  ).toMatchObject({ isError: true });
});

it("acknowledges only admitted sends, never resume or HTTP rejection", async () => {
  const accepted = vi.fn();
  const request = options("12", { onMessageAccepted: accepted });
  await run([{ status: "completed" }], request);
  expect(accepted).toHaveBeenCalledExactlyOnceWith("execute");
  accepted.mockClear();
  await run(
    [{ status: "completed" }],
    options("12", { onMessageAccepted: accepted, resume: true })
  );
  expect(accepted).not.toHaveBeenCalled();
  api.runAgent.mockRejectedValueOnce(new Error("Admission rejected"));
  const generator = remoteChatModelAdapter.run(request);
  if (Symbol.asyncIterator in generator) {
    try {
      for await (const _result of generator) {
        /* Drain the request failure. */
      }
    } catch {
      /* The adapter may propagate admission failures. */
    }
  }
  expect(accepted).not.toHaveBeenCalled();
});

it("stops a connecting Workbench run by its exact server ID before sending a follow-up", async () => {
  const controller = new AbortController();
  const accepted = vi.fn();
  const custom = { workbenchConfig: { mode: "generic_chat" }, onMessageAccepted: accepted };
  let finishAdmission!: () => void;
  let finishStop!: () => void;
  const requestCount = api.runAgent.mock.calls.length;
  api.stop.mockClear().mockImplementationOnce(() => new Promise<void>((resolve) => {
    finishStop = resolve;
  }));
  api.runAgent.mockImplementationOnce((_params, _signal, onConversation, _onVersion, onRun) =>
    new Promise((resolve) => {
      finishAdmission = () => {
        onConversation("93");
        onRun("a".repeat(32));
        resolve(new ReadableStream().getReader());
      };
    })
  ).mockResolvedValueOnce({ type: "json", data: {} });

  const first = (remoteChatModelAdapter.run({
    ...options("93", custom),
    abortSignal: controller.signal,
  }) as AsyncGenerator).next();
  await vi.waitFor(() => expect(finishAdmission).toBeDefined());
  controller.abort();
  expect(api.runAgent.mock.lastCall?.[1].aborted).toBe(false);
  expect(api.stop).not.toHaveBeenCalled();
  const followUp = (remoteChatModelAdapter.run(options("93", custom)) as AsyncGenerator).next();

  finishAdmission();
  await vi.waitFor(() => expect(api.stop).toHaveBeenCalledExactlyOnceWith("a".repeat(32), undefined, expect.any(AbortSignal)));
  expect(api.runAgent.mock.calls).toHaveLength(requestCount + 1);
  expect(api.getById).not.toHaveBeenCalled();
  api.getById.mockResolvedValueOnce({});
  finishStop();
  await first;
  await followUp;
  expect(api.getById).toHaveBeenCalledExactlyOnceWith("93", expect.objectContaining({ turnLimit: 1 }));
  expect(accepted).toHaveBeenCalledExactlyOnceWith("execute");
  expect(api.runAgent.mock.calls).toHaveLength(requestCount + 2);
});

it.each(["failed", "stopped"])(
  "retains the real %s terminal outcome",
  async (outcome) => {
    const results = await collectResults([
      { type: "error", content: "provider rejected" },
      { status: outcome },
    ]);
    expect(results[0].status).toEqual({ type: "running" });
    expect(results.at(-1)?.status).toMatchObject({
      type: "incomplete",
      reason: outcome === "failed" ? "error" : "cancelled",
    });
  }
);

it("does not convert a recoverable warning into failure", async () => {
  const result = await run([
    { type: "warning", content: "retrying" },
    { type: "final_answer", content: "done" },
    { status: "completed" },
  ]);
  expect(result.status).toMatchObject({ type: "complete" });
});

const stepLimitPayload = JSON.stringify({
  completedSteps: 1,
  maxSteps: 1,
  message: "",
});

async function withChineseStepLimitMessages(test: () => Promise<void>) {
  const i18n = await i18next.createInstance().init({
    lng: "zh",
    resources: { zh: { translation: zh } },
  });
  const translation = vi.spyOn(i18next, "t").mockImplementation(i18n);
  try {
    await test();
  } finally {
    translation.mockRestore();
  }
}

it("shows a localized step limit warning and preserves the following summary", async () => {
  await withChineseStepLimitMessages(async () => {
    const results = await collectResults([
      { type: "max_steps_reached", content: stepLimitPayload },
      { type: "final_answer", content: "Summary of completed work" },
      { status: "completed" },
    ]);
    const warning = {
      type: "text",
      text: "已达到最大步数限制（1 步）。",
      isWarning: true,
    };
    expect(results[0]?.content).toContainEqual(expect.objectContaining(warning));
    expect(results.at(-1)?.content).toContainEqual(expect.objectContaining(warning));
    expect(results.at(-1)?.content).toContainEqual(
      expect.objectContaining({ type: "text", text: "Summary of completed work" })
    );
    expect(results.at(-1)?.status).toMatchObject({ type: "complete" });
    expect(JSON.stringify(results)).not.toContain("completedSteps");
  });
});

it("uses a generic warning for malformed step limit data in the buffered stream tail", async () => {
  await withChineseStepLimitMessages(async () => {
    const results = await collectResults(
      [{ type: "max_steps_reached", content: '{"completedSteps":' }],
      options(),
      false
    );
    expect(results.at(-1)?.content).toContainEqual(
      expect.objectContaining({
        type: "text",
        text: "已达到最大步数限制。",
        isWarning: true,
      })
    );
    expect(JSON.stringify(results)).not.toContain("completedSteps");
  });
});

it("restores step limit warnings with and without a saved summary", async () => {
  await withChineseStepLimitMessages(async () => {
    const adapter = new RemoteConversationHistoryAdapter(
      () => "12",
      async () => ({ remoteId: "12" }),
      async () =>
        ({
          conversation_id: 12,
          message: [
            {
              role: "assistant",
              message_id: 2,
              message: [
                { type: "max_steps_reached", content: stepLimitPayload },
                { type: "final_answer", content: "Saved summary" },
              ],
            },
            {
              role: "assistant",
              message_id: 3,
              message: [{ type: "max_steps_reached", content: "invalid payload" }],
            },
          ],
        }) as any
    );
    const repository = await adapter.load();
    const messages = repository.messages.map(({ message }) => message.content);
    expect(messages[0]).toContainEqual(
      expect.objectContaining({ text: "已达到最大步数限制（1 步）。", isWarning: true })
    );
    expect(messages[0]).toContainEqual(expect.objectContaining({ text: "Saved summary" }));
    expect(messages[1]).toContainEqual(
      expect.objectContaining({ text: "已达到最大步数限制。", isWarning: true })
    );
    expect(JSON.stringify(messages)).not.toMatch(/completedSteps|invalid payload/);
  });
});

it.each([true, false])(
  "keeps Workbench creation running after a recoverable error (final answer: %s)",
  async (hasFinalAnswer) => {
    const results = await collectResults(
      [
        { type: "error", content: "Intermediate error" },
        {
          type: "human_interaction",
          unit_index: 9,
          content: {
            schema_version: 1,
            questions: [
              { id: "goal", type: "text", title: "What is the goal?" },
            ],
          },
        },
        ...(hasFinalAnswer ? [{ type: "final_answer", content: "Done" }] : []),
        { status: "completed" },
      ],
      options("12", {
        runtimeMode: "nl2agent",
        agentId: 42,
        persistCreationHistory: true,
      })
    );
    expect(results[0].content).toContainEqual(
      expect.objectContaining({ type: "text", text: "Intermediate error" })
    );
    for (const result of results.slice(0, -1)) {
      expect(result.status).toEqual({ type: "running" });
    }
    expect(results[1].content).toContainEqual(
      expect.objectContaining({
        type: "data",
        name: "clarification",
        data: expect.objectContaining({ completed: undefined }),
      })
    );
    expect(results.at(-1)?.status).toEqual({
      type: "complete",
      reason: "stop",
    });
  }
);

it("uses the saved terminal result after a resumed stream ends without one", async () => {
  const saved = {
    content: [{ type: "text", text: "Saved answer" }],
    status: { type: "complete", reason: "stop" },
  };
  const loadPersistedReplay = vi.fn().mockResolvedValue({
    state: "terminal",
    result: saved,
  });
  const result = await run(
    [{ type: "error", content: "Intermediate error" }],
    options("12", { resume: true, loadPersistedReplay })
  );
  expect(loadPersistedReplay).toHaveBeenCalledOnce();
  expect(result).toEqual(saved);
});

it("preserves received content when the resume detail query rejects", async () => {
  const loadPersistedReplay = vi
    .fn()
    .mockRejectedValue(new Error("detail timeout"));
  const result = await run(
    [{ type: "final_answer", content: "Received answer" }],
    options("12", { resume: true, loadPersistedReplay })
  );
  expect(loadPersistedReplay).toHaveBeenCalledOnce();
  expect(result).toMatchObject({
    content: [
      expect.objectContaining({ type: "text", text: "Received answer" }),
    ],
    status: { type: "complete", reason: "stop" },
  });
});

it("keeps the legacy failure fallback at EOF without a terminal event", async () => {
  const results = await collectResults([
    { type: "error", content: "Legacy execution error" },
  ]);
  expect(results[0].status).toEqual({ type: "running" });
  expect(results.at(-1)?.status).toEqual({
    type: "incomplete",
    reason: "error",
  });
});

it.each(["failed", "stopped", "pending", "streaming"])(
  "hydrates historical %s with a reconnectable runtime status",
  async (outcome) => {
    const adapter = new RemoteConversationHistoryAdapter(
      () => "12",
      async () => ({ remoteId: "12" }),
      async () =>
        ({
          conversation_id: 12,
          message: [
            { role: "user", message_id: 1, message: "question" },
            {
              role: "assistant",
              message_id: 2,
              status: outcome,
              message: [{ type: "error", content: "old failure" }],
            },
          ],
        }) as any
    );
    const repository = await adapter.load();
    expect(repository.messages.at(-1)?.message.status).toMatchObject(
      outcome === "pending" || outcome === "streaming"
        ? { type: "complete" }
        : {
            type: "incomplete",
            reason: outcome === "failed" ? "error" : "cancelled",
          }
    );
  }
);

it("deduplicates replayed step durations using their persisted unit identity", async () => {
  const metric = {
    type: "token_count",
    unit_index: 1,
    content: JSON.stringify({
      step_number: 1,
      duration: 2,
      total_output_tokens: 20,
    }),
  };
  const result = await run([
    metric,
    metric,
    {
      type: "token_count",
      unit_index: 2,
      content: JSON.stringify({
        step_number: 2,
        duration: 3,
        total_output_tokens: 50,
      }),
    },
    { status: "completed" },
  ]);
  expect((result.metadata as any).timing.totalStreamTime).toBe(5000);
});

it("keeps concurrent conversation timing counters independent", async () => {
  const controllers = new Map<
    number,
    ReadableStreamDefaultController<Uint8Array>
  >();
  api.runAgent.mockImplementation(async (body) =>
    new ReadableStream<Uint8Array>({
      start(controller) {
        controllers.set(Number(body.conversation_id), controller as any);
      },
    }).getReader()
  );
  const collect = async (id: string) => {
    const iterator = remoteChatModelAdapter.run(options(id));
    let last: any;
    if (Symbol.asyncIterator in iterator)
      for await (const result of iterator) last = result;
    return last;
  };
  const a = collect("12"),
    b = collect("13");
  await vi.waitFor(() => expect(controllers.size).toBe(2));
  const emit = (id: number, step: number, duration: number) =>
    controllers
      .get(id)!
      .enqueue(
        new TextEncoder().encode(
          `data: ${JSON.stringify({ type: "token_count", unit_index: step, content: JSON.stringify({ step_number: step, duration }) })}\n\n`
        )
      );
  emit(12, 1, 2);
  emit(13, 1, 7);
  emit(12, 2, 3);
  controllers.forEach((controller) => controller.close());
  const [first, second] = await Promise.all([a, b]);
  expect(first.metadata.timing.totalStreamTime).toBe(5000);
  expect(second.metadata.timing.totalStreamTime).toBe(7000);
});

it("keeps sandbox receipts on the same call across live, resumed and stored conversations", async () => {
  const tool = {
    type: "tool",
    tool_name: "run_sandbox_command",
    content: "{}",
    invocation_id: "root",
  };
  const receipt = {
    phase: "unconfirmed",
    status: "unknown",
    instance: "abcdef123456",
    level: "kubernetes",
    scope: "system",
    mutation: "unknown",
    elapsed_ms: 8,
    exit_code: null,
  };
  const events = [
    { ...tool, tool_call_id: "a" },
    { ...tool, tool_call_id: "b" },
    {
      type: "sandbox_execution",
      tool_call_id: "a",
      invocation_id: "root",
      content: JSON.stringify(receipt),
    },
    {
      type: "execution_logs",
      tool_call_id: "b",
      content: JSON.stringify(receipt),
    },
  ];
  const adapter = new RemoteConversationHistoryAdapter(
    () => "12",
    async () => ({ remoteId: "12" }),
    async () =>
      ({
        conversation_id: 12,
        message: [{ role: "assistant", message_id: 2, message: events }],
      }) as unknown as ApiConversationDetail
  );
  const history = (await adapter.load()).messages.at(-1)?.message;
  const stream = [...events, { status: "completed" }];
  for (const result of [
    history,
    await run(stream),
    await run(stream, options("12", { resume: true })),
  ]) {
    const calls = result?.content?.filter((part) => part.type === "tool-call");
    expect(calls).toHaveLength(2);
    expect(calls?.[0]).toMatchObject({ sandboxExecution: receipt });
    expect(calls?.[1]).not.toHaveProperty("sandboxExecution");
  }
});
