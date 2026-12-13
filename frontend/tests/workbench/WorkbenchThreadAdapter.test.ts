// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, it, vi } from "vitest";
import { createConversationThreadListAdapter } from "@/app/newchat/adapter/conversation-thread-list-adapter";
import { conversationService } from "@/services/conversationService";

const pinKey = "workbench-test-pins";
const listed = {
  conversation_id: 1,
  conversation_title: "Recent",
  create_time: Date.now(),
  update_time: Date.now(),
};
const metadata = { total: 31, today: 1, last_7_days: 0, older: 30 };

it("hydrates a pinned Workbench history beyond the initial page without advancing its cursor", async () => {
  localStorage.setItem(pinKey, '["42"]');
  const list = vi
    .spyOn(conversationService, "getList")
    .mockResolvedValueOnce({ items: [listed], metadata })
    .mockResolvedValueOnce({
      items: [
        { ...listed, conversation_id: 42 },
        { ...listed, conversation_id: 2 },
      ],
      metadata,
    });
  const pins = vi
    .spyOn(conversationService, "getWorkbenchPins")
    .mockResolvedValue({
      items: [
        {
          ...listed,
          conversation_id: 42,
          conversation_title: "Pinned older",
          pinned_at: new Date().toISOString(),
        },
      ],
    });
  const adapter = createConversationThreadListAdapter("workbench", pinKey);
  const first = await adapter.list({});
  expect(first.threads.map((item) => item.remoteId)).toEqual(["1", "42"]);
  expect(first.nextCursor).toBe("1");
  expect(pins).toHaveBeenCalledTimes(1);
  const next = await adapter.list({ after: first.nextCursor });
  expect(next.threads.map((item) => item.remoteId)).toEqual(["2"]);
  expect(next.nextCursor).toBe("3");
  expect(list.mock.lastCall?.[0]).toMatchObject({
    offset: 1,
    limit: 20,
    conversationType: "workbench",
  });
  expect(pins).toHaveBeenCalledTimes(1);
});

it("keeps the first row for duplicate history IDs without changing the cursor", async () => {
  vi.spyOn(conversationService, "getList").mockResolvedValue({
    items: [
      listed,
      { ...listed, conversation_id: 2, conversation_title: "Second" },
      { ...listed, conversation_title: "Duplicate with different metadata" },
    ],
    metadata,
    next_cursor: "server-boundary",
  });
  const adapter = createConversationThreadListAdapter("workbench");

  const page = await adapter.list({});

  expect(page.threads.map(({ remoteId, title }) => [remoteId, title])).toEqual([
    ["1", "Recent"],
    ["2", "Second"],
  ]);
  expect(page.nextCursor).toBe("activity:server-boundary");
});

it("publishes ready pins before a competing refresh begins", async () => {
  vi.spyOn(conversationService, "getList").mockResolvedValue({
    items: [listed],
    metadata,
    next_cursor: null,
  });
  type Pins = Awaited<ReturnType<typeof conversationService.getWorkbenchPins>>;
  let resolvePins!: (result: Pins) => void;
  let notifyStarted!: () => void;
  const started = new Promise<void>((resolve) => {
    notifyStarted = resolve;
  });
  const firstPins = new Promise<Pins>((resolve) => {
    resolvePins = resolve;
  });
  const loadPins = vi
    .fn()
    .mockImplementationOnce(() => {
      notifyStarted();
      return firstPins;
    })
    .mockResolvedValue({ items: [] });
  const adapter = createConversationThreadListAdapter(
    "workbench",
    pinKey,
    loadPins
  );
  const order: string[] = [];
  const first = adapter.list({}).then((result) => {
    order.push("first result");
    return result;
  });
  await started;

  resolvePins({
    items: [
      { ...listed, conversation_id: 42, pinned_at: new Date().toISOString() },
    ],
  });
  await Promise.resolve();
  const next = new Promise<void>((resolve, reject) => {
    queueMicrotask(() => {
      order.push("next refresh");
      void adapter.list({}).then(() => resolve(), reject);
    });
  });

  expect((await first).threads.map((item) => item.remoteId)).toEqual([
    "1",
    "42",
  ]);
  await next;
  expect(order).toEqual(["first result", "next refresh"]);
});

it("does not refetch a pin already present in the initial page", async () => {
  localStorage.setItem(pinKey, '["1"]');
  vi.spyOn(conversationService, "getList").mockResolvedValue({
    items: [listed],
    metadata,
  });
  vi.spyOn(conversationService, "getWorkbenchPins").mockResolvedValue({
    items: [{ ...listed, pinned_at: new Date().toISOString() }],
  });
  const detail = vi.spyOn(conversationService, "getById");
  expect(
    (await createConversationThreadListAdapter("workbench", pinKey).list({}))
      .threads
  ).toHaveLength(1);
  expect(detail).not.toHaveBeenCalled();
});

it("missing or foreign pins cannot fail ordinary history or hide later rows", async () => {
  localStorage.setItem(pinKey, '["42","43"]');
  vi.spyOn(conversationService, "getList").mockResolvedValue({
    items: [listed],
    metadata,
  });
  vi.spyOn(conversationService, "getWorkbenchPins").mockRejectedValue(
    new Error("Not accessible")
  );
  const response = await createConversationThreadListAdapter(
    "workbench",
    pinKey
  ).list({});
  expect(response.threads.map((item) => item.remoteId)).toEqual(["1"]);
  expect(response.nextCursor).toBe("1");
  expect(localStorage.getItem(pinKey)).toBe('["42","43"]');
});

it("leaves Agent-chat history to grouped loading even when a legacy pin scope is supplied", async () => {
  localStorage.setItem(pinKey, '["42"]');
  const list = vi.spyOn(conversationService, "getList");
  const pins = vi.spyOn(conversationService, "getWorkbenchPins");
  const detail = vi.spyOn(conversationService, "getById");
  const loadPins = vi.fn();
  const adapter = createConversationThreadListAdapter(
    "agent_chat",
    pinKey,
    loadPins
  );
  expect(await adapter.list({})).toEqual({ threads: [] });
  expect(await adapter.list({ after: "20" })).toEqual({ threads: [] });
  expect(list).not.toHaveBeenCalled();
  expect(detail).not.toHaveBeenCalled();
  expect(pins).not.toHaveBeenCalled();
  expect(loadPins).not.toHaveBeenCalled();
  expect(localStorage.getItem(pinKey)).toBe('["42"]');
});

it("unsent Workbench drafts have distinct local identities without backend creation", async () => {
  const requests = vi.spyOn(globalThis, "fetch");
  const adapter = createConversationThreadListAdapter("workbench");
  const a = await adapter.initialize("draft-a"),
    b = await adapter.initialize("draft-b");
  expect(a.remoteId).toBe("workbench-draft:draft-a");
  expect(b.remoteId).toBe("workbench-draft:draft-b");
  expect(a.remoteId).not.toBe(b.remoteId);
  expect(requests).not.toHaveBeenCalled();
});

it("ordinary Agent drafts have distinct local identities without backend creation", async () => {
  const requests = vi.spyOn(globalThis, "fetch");
  const adapter = createConversationThreadListAdapter("agent_chat");
  expect(await adapter.initialize("draft-a")).toEqual({
    remoteId: "agent-draft:draft-a",
    externalId: "",
  });
  expect(await adapter.initialize("draft-b")).toEqual({
    remoteId: "agent-draft:draft-b",
    externalId: "",
  });
  expect(requests).not.toHaveBeenCalled();
});

it("uses an injected refreshed pin snapshot when reloading history and deduplicates the next page", async () => {
  const list = vi
    .spyOn(conversationService, "getList")
    .mockResolvedValueOnce({ items: [listed], metadata })
    .mockResolvedValueOnce({
      items: [
        { ...listed, conversation_id: 42 },
        { ...listed, conversation_id: 2 },
      ],
      metadata,
    });
  const network = vi.spyOn(conversationService, "getWorkbenchPins");
  const load = vi.fn().mockResolvedValue({
    items: [
      { ...listed, conversation_id: 42, pinned_at: new Date().toISOString() },
    ],
  });
  const adapter = createConversationThreadListAdapter(
    "workbench",
    pinKey,
    load
  );
  const first = await adapter.list({});
  expect(first.threads.map((item) => item.remoteId)).toEqual(["1", "42"]);
  const next = await adapter.list({ after: first.nextCursor });
  expect(next.threads.map((item) => item.remoteId)).toEqual(["2"]);
  expect(next.nextCursor).toBe("3");
  expect(load).toHaveBeenCalledTimes(1);
  expect(network).not.toHaveBeenCalled();
  expect(list).toHaveBeenCalledTimes(2);
});
