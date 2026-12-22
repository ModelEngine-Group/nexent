// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useFirstConversationSubmission } from "@/hooks/chat/useFirstConversationSubmission";
import { conversationService } from "@/services/conversationService";

const identity = "first-submission-title-test";
const storageKey = JSON.stringify(["first-conversation", "workbench", identity]);
const receipt = {
  conversation_id: 42,
  run_id: "run",
  status: "admitted" as const,
  title: "Recovered title",
};

afterEach(() => {
  sessionStorage.removeItem(storageKey);
  window.history.replaceState(null, "", "/");
  vi.restoreAllMocks();
});

it("shows the stored title when a managed first send is acknowledged", async () => {
  const read = vi.spyOn(conversationService, "getFirstSubmission").mockResolvedValue(receipt);
  const onTitle = vi.fn();
  const { result } = renderHook(() => useFirstConversationSubmission({
    identity, entrypoint: "workbench", ready: true, canRestore: true, onTitle,
  }));

  let id = "";
  act(() => {
    id = result.current.handle.begin("{}", "First message");
    result.current.handle.acknowledged(id, "42", true);
  });

  await waitFor(() => expect(onTitle).toHaveBeenCalledWith("42", receipt.title));
  expect(read).toHaveBeenCalledWith(id);
});

it("uses the saved receipt for a reopened conversation without resubmitting the first message", async () => {
  window.history.replaceState(null, "", "/workbench?conversation_id=42");
  const id = "first-" + "a".repeat(32);
  sessionStorage.setItem(storageKey, JSON.stringify({ id, body: "{}", text: "First message", conversationId: "42" }));
  const read = vi.spyOn(conversationService, "getFirstSubmission").mockResolvedValue(receipt);
  const retry = vi.spyOn(conversationService, "retryFirstSubmission");
  const onTitle = vi.fn();

  renderHook(() => useFirstConversationSubmission({
    identity, entrypoint: "workbench", ready: true, canRestore: false, onTitle,
  }));

  await waitFor(() => expect(onTitle).toHaveBeenCalledWith("42", receipt.title));
  expect(read).toHaveBeenCalledOnce();
  expect(retry).not.toHaveBeenCalled();
  expect(sessionStorage.getItem(storageKey)).toBeNull();
});

it("keeps polling a reopened receipt until the stored title arrives", async () => {
  vi.useFakeTimers();
  try {
    window.history.replaceState(null, "", "/workbench?conversation_id=42");
    const id = "first-" + "b".repeat(32);
    sessionStorage.setItem(storageKey, JSON.stringify({ id, body: "{}", text: "First message", conversationId: "42" }));
    const read = vi.spyOn(conversationService, "getFirstSubmission")
      .mockResolvedValueOnce({ ...receipt, title: null })
      .mockResolvedValue(receipt);
    const onTitle = vi.fn();
    renderHook(() => useFirstConversationSubmission({
      identity, entrypoint: "workbench", ready: true, canRestore: false, onTitle,
    }));

    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(onTitle).not.toHaveBeenCalled();
    expect(sessionStorage.getItem(storageKey)).not.toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(read).toHaveBeenCalledTimes(2);
    expect(onTitle).toHaveBeenCalledWith("42", receipt.title);
    expect(sessionStorage.getItem(storageKey)).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});


it("starts a linked agent without recovering a previous send and preserves retries", async () => {
  const key = JSON.stringify(["first-conversation", "chat", identity]);
  const id = "first-" + "a".repeat(32);
  sessionStorage.setItem(key, JSON.stringify({ id, body: "{}", text: "Hi", conversationId: "94" }));
  window.history.replaceState(null, "", "/newchat?agent_id=48&entry=automation");
  const read = vi.spyOn(conversationService, "getFirstSubmission").mockResolvedValue(receipt);
  const { result } = renderHook(() => useFirstConversationSubmission({
    identity, entrypoint: "chat", ready: true, canRestore: true, onTitle: vi.fn(),
  }));
  expect(read).not.toHaveBeenCalled();
  const next = result.current.handle.begin("{}", "Hi");
  expect(next).not.toBe(id);
  expect(window.location.search).toBe("?entry=automation");
  expect(result.current.handle.begin("{}", "Hi")).toBe(next);
  sessionStorage.removeItem(key);
});
