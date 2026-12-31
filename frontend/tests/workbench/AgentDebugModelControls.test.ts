// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { beforeEach, expect, it, vi } from "vitest";
import type { ChatModelRunOptions } from "@assistant-ui/react";
import { createVersionCompareAdapter } from "@/app/agents/versions/useVersionCompareRuntime";
import { remoteChatModelAdapter } from "@/app/newchat/adapter/remote-chat-model-adapter";
import { ApiError } from "@/services/api";
import { subscribeRejectedSelection } from "@/features/model-controls/rejectedSelection";

import {
  patchModelDraft,
  snapshotModelDrafts,
} from "@/lib/conversationModelDrafts";

const service = vi.hoisted(() => ({ runAgent: vi.fn() }));
vi.mock("@/services/conversationService", () => ({
  conversationService: service,
}));
vi.mock("@/lib/logger", () => ({
  default: { log: vi.fn(), warn: vi.fn(), error: vi.fn() },
}));

beforeEach(() => {
  service.runAgent.mockReset().mockResolvedValue({ type: "json", data: {} });
});

function debugOptions(config: Record<string, unknown>) {
  return {
    messages: [
      {
        id: "prior",
        role: "assistant",
        content: [{ type: "text", text: "old" }],
      },
      { id: "query", role: "user", content: [{ type: "text", text: "hello" }] },
    ],
    context: {
      config: {
        modelName: "11",
        reasoningCapability: {
          status: "supported",
          controls: [{ type: "toggle" }, { type: "effort" }],
          levels: ["low", "xhigh"],
        },
        ...config,
      },
    },
    abortSignal: new AbortController().signal,
    runConfig: {
      custom: {
        runtimeMode: "agent-debug",
        agentId: 7,
        modelId: "12",
        agentVersionNo: 3,
        threadId: "99",
      },
    },
    unstable_threadId: "debug-a",
  } as unknown as ChatModelRunOptions;
}

async function consume(
  input: ChatModelRunOptions,
  adapter = remoteChatModelAdapter
) {
  const run = adapter.run(input);
  if (Symbol.asyncIterator in run) {
    for await (const result of run) {
      void result;
    }
  } else await run;
  return service.runAgent.mock.calls.at(-1)![0];
}

it.each([
  { versionNo: 3, modelId: undefined },
  { versionNo: 4, modelId: "22" },
])(
  "sends only the explicit model override for version $versionNo",
  async ({ versionNo, modelId }) => {
    const input = {
      ...debugOptions({}),
      runConfig: { custom: modelId ? { modelId } : {} },
    };
    const adapter = createVersionCompareAdapter(7, versionNo);
    const body = JSON.parse(JSON.stringify(await consume(input, adapter)));
    expect(body).toMatchObject({
      agent_id: 7,
      version_no: versionNo,
      is_debug: true,
    });
    if (modelId === undefined) expect(body).not.toHaveProperty("model_id");
    else expect(body.model_id).toBe(Number(modelId));
  }
);

it.each([
  { enable_thinking: false, temperature: 0, top_p: 0.8 },
  {
    enable_thinking: true,
    reasoning_effort: "low",
    temperature: 0.4,
    top_p: 1,
  },
  { enable_thinking: true, reasoning_budget_tokens: 4096 },
])(
  "sends debug parameters through the canonical draft map %j",
  async (values) => {
    const scope = `debug-${JSON.stringify(values)}`;
    patchModelDraft(scope, 12, values, []);
    const input = debugOptions({});
    Object.assign(input.runConfig!.custom!, { modelPreferenceScope: scope });
    const body = await consume(input);
    expect(body.model_parameter_preferences).toEqual({ "12": values });
    expect(body).toMatchObject({
      model_id: 12,
      agent_id: 7,
      version_no: 3,
      is_debug: true,
    });
    expect(body.conversation_id).toBeUndefined();
    expect(body.generation_config).toBeUndefined();
    expect(body.reasoning_effort).toBeUndefined();
    expect(snapshotModelDrafts(scope)).toEqual({ "12": values });
  }
);

it("keeps omitted debug intent and existing sampling exclusion unchanged", async () => {
  const body = await consume(debugOptions({ temperature: 0.4, top_p: 0.8 }));
  expect(body.generation_config).toBeUndefined();
});

it.each([true, false, undefined])(
  "serializes the debug planning flag %j without changing run identity",
  async (enablePlan) => {
    const base = debugOptions({});
    const input = {
      ...base,
      runConfig: {
        ...base.runConfig,
        custom: { ...base.runConfig?.custom, enablePlan },
      },
    };
    const body = await consume(input);
    expect(body.enable_plan).toBe(enablePlan === true);
    expect(body).toMatchObject({ agent_id: 7, model_id: 12, is_debug: true });
  }
);

it("ignores obsolete ModelContext parameter snapshots", async () => {
  const body = await consume(
    debugOptions({
      deepThinking: true,
      reasoningEffort: "high",
      temperature: 0.4,
      top_p: 0.8,
    })
  );
  expect(body.generation_config).toBeUndefined();
  expect(body.reasoning_effort).toBeUndefined();
});

it("preserves canonical debug drafts when the backend rejects the run", async () => {
  const scope = "debug-failed-run";
  patchModelDraft(scope, 12, { enable_thinking: false }, []);
  const input = debugOptions({});
  Object.assign(input.runConfig!.custom!, { modelPreferenceScope: scope });
  service.runAgent.mockRejectedValueOnce(new Error("offline"));
  await expect(consume(input)).rejects.toThrow("offline");
  expect(snapshotModelDrafts(scope)).toEqual({
    "12": { enable_thinking: false },
  });
});

it.each([48, 7, undefined])(
  "only rejects the root selection when the error belongs to it (Agent %s)",
  async (agentId) => {
    const rejected = vi.fn();
    const unsubscribe = subscribeRejectedSelection(rejected);
    try {
      service.runAgent.mockRejectedValueOnce(
        new ApiError(
          "model_not_available",
          "No model",
          agentId === undefined ? undefined : { agent_id: agentId }
        )
      );
      await expect(consume(debugOptions({}))).rejects.toThrow("No model");
      if (agentId === 48) expect(rejected.mock.calls).toEqual([]);
      else expect(rejected).toHaveBeenCalledWith(12);
    } finally {
      unsubscribe();
    }
  }
);
