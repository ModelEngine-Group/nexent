// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import i18next from "i18next";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useFirstConversationSubmission } from "@/hooks/chat/useFirstConversationSubmission";
import { conversationService } from "@/services/conversationService";

const identity = "first-submission-title-test";
const storageKey = JSON.stringify([
  "first-conversation",
  "workbench",
  identity,
]);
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

it("keeps the Workbench route usable before and after receipt cleanup", async () => {
  window.history.replaceState(
    { keep: true },
    "",
    "/team/zh/workbench?filter=x#panel"
  );
  const length = window.history.length;
  let finish!: (value: typeof receipt) => void;
  const read = vi
    .spyOn(conversationService, "getFirstSubmission")
    .mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve;
      })
    );
  const onTitle = vi.fn();
  const { result, rerender } = renderHook((activeConversationId?: string) =>
    useFirstConversationSubmission({
      identity,
      entrypoint: "workbench",
      ready: true,
      canRestore: !activeConversationId,
      activeThreadId: "draft",
      activeConversationId,
      onTitle,
    })
  );
  act(() => {
    const handle = result.current.handle;
    handle.acknowledged(
      handle.begin("{}", "Hello", "draft"),
      "42",
      true,
      vi.fn()
    );
  });
  rerender("42");
  expect(window.location.search).toBe("?filter=x&conversation_id=42");
  expect(result.current.configurationPending).toBe("local");
  expect(sessionStorage.getItem(storageKey)).not.toBeNull();
  await act(async () => finish(receipt));
  expect(read).toHaveBeenCalledTimes(1);
  expect(sessionStorage.getItem(storageKey)).toBeNull();
  expect(window.location.pathname).toBe("/team/zh/workbench");
  expect(window.location.search).toBe("?filter=x&conversation_id=42");
  expect(window.location.hash).toBe("#panel");
  expect(window.history.state).toEqual({ keep: true });
  expect(window.history.length).toBe(length);
});

it("retains a fast receipt until the active thread publishes its server ID", async () => {
  vi.spyOn(conversationService, "getFirstSubmission").mockResolvedValue(
    receipt
  );
  const { result, rerender } = renderHook((activeConversationId?: string) =>
    useFirstConversationSubmission({
      identity,
      entrypoint: "workbench",
      ready: true,
      canRestore: false,
      activeConversationId,
      onTitle: vi.fn(),
    })
  );
  await act(async () => {
    const handle = result.current.handle;
    handle.acknowledged(handle.begin("{}", "First"), "42", true);
  });
  expect(sessionStorage.getItem(storageKey)).not.toBeNull();
  rerender("42");
  expect(window.location.search).toBe("?conversation_id=42");
  expect(sessionStorage.getItem(storageKey)).toBeNull();
});

it("shows the stored title when a managed first send is acknowledged", async () => {
  const read = vi
    .spyOn(conversationService, "getFirstSubmission")
    .mockResolvedValue(receipt);
  const onTitle = vi.fn();
  const { result } = renderHook(() =>
    useFirstConversationSubmission({
      identity,
      entrypoint: "workbench",
      ready: true,
      canRestore: true,
      onTitle,
    })
  );

  let id = "";
  act(() => {
    id = result.current.handle.begin("{}", "First message");
    result.current.handle.acknowledged(id, "42", true);
  });

  await waitFor(() =>
    expect(onTitle).toHaveBeenCalledWith("42", receipt.title)
  );
  expect(read).toHaveBeenCalledWith(id);
});

it.each(["thread_id", "conversation_id"])(
  "does not restore a different pending submission over an explicit %s",
  (parameter) => {
    window.history.replaceState({}, "", "/workbench?" + parameter + "=43");
    sessionStorage.setItem(
      storageKey,
      JSON.stringify({
        id: "first-" + "c".repeat(32),
        conversationId: "42",
        body: "{}",
        text: "Old message",
      })
    );
    const read = vi.spyOn(conversationService, "getFirstSubmission");
    const { result } = renderHook(() =>
      useFirstConversationSubmission({
        identity,
        entrypoint: "workbench",
        ready: true,
        canRestore: true,
        onTitle: vi.fn(),
      })
    );
    expect(result.current.waiting).toBe(false);
    expect(read).not.toHaveBeenCalled();
    expect(window.location.search).toBe("?" + parameter + "=43");
  }
);

it("uses the saved receipt for a reopened conversation without resubmitting the first message", async () => {
  window.history.replaceState(null, "", "/workbench?conversation_id=42");
  const id = "first-" + "a".repeat(32);
  sessionStorage.setItem(
    storageKey,
    JSON.stringify({
      id,
      body: "{}",
      text: "First message",
      conversationId: "42",
    })
  );
  const read = vi
    .spyOn(conversationService, "getFirstSubmission")
    .mockResolvedValue(receipt);
  const retry = vi.spyOn(conversationService, "retryFirstSubmission");
  const onTitle = vi.fn();

  renderHook(() =>
    useFirstConversationSubmission({
      identity,
      entrypoint: "workbench",
      ready: true,
      canRestore: false,
      onTitle,
    })
  );

  await waitFor(() =>
    expect(onTitle).toHaveBeenCalledWith("42", receipt.title)
  );
  expect(read).toHaveBeenCalledOnce();
  expect(retry).not.toHaveBeenCalled();
  expect(sessionStorage.getItem(storageKey)).toBeNull();
});

it("keeps polling a reopened receipt until the stored title arrives", async () => {
  vi.useFakeTimers();
  try {
    window.history.replaceState(null, "", "/workbench?conversation_id=42");
    const id = "first-" + "b".repeat(32);
    sessionStorage.setItem(
      storageKey,
      JSON.stringify({
        id,
        body: "{}",
        text: "First message",
        conversationId: "42",
      })
    );
    const read = vi
      .spyOn(conversationService, "getFirstSubmission")
      .mockResolvedValueOnce({ ...receipt, title: null })
      .mockResolvedValue(receipt);
    const onTitle = vi.fn();
    renderHook(() =>
      useFirstConversationSubmission({
        identity,
        entrypoint: "workbench",
        ready: true,
        canRestore: false,
        onTitle,
      })
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(onTitle).not.toHaveBeenCalled();
    expect(sessionStorage.getItem(storageKey)).not.toBeNull();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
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

it("separates identical first messages in different drafts and retries only an unconfirmed submission", () => {
  const { result } = renderHook(() =>
    useFirstConversationSubmission({
      identity,
      entrypoint: "workbench",
      ready: true,
      canRestore: true,
      onTitle: vi.fn(),
    })
  );
  const handle = result.current.handle;
  const first = handle.begin("{}", "hello", "a");
  expect(handle.begin("{}", "hello", "a")).toBe(first);
  expect(handle.begin("{}", "hello", "b")).not.toBe(first);
  const second = handle.begin("{}", "hello", "b");
  act(() => handle.acknowledged(second, "42"));
  expect(handle.begin("{}", "hello", "b")).not.toBe(second);
});

it("waits for admission even when the title arrives first and never reads an unconfirmed local detail", async () => {
  vi.useFakeTimers();
  try {
    const details = {
      load: vi.fn().mockResolvedValue({ conversation_id: 42 }),
      invalidate: vi.fn(),
      refresh: vi.fn(),
    };
    const onTitle = vi.fn();
    const admitted = vi.fn();
    vi.spyOn(conversationService, "getFirstSubmission")
      .mockResolvedValueOnce({ ...receipt, status: "queued" })
      .mockResolvedValue(receipt);
    const { result, rerender } = renderHook((activeConversationId?: string) =>
      useFirstConversationSubmission({
        identity,
        entrypoint: "workbench",
        ready: true,
        canRestore: !activeConversationId,
        onTitle,
        activeConversationId,
        conversationDetails: details,
      })
    );
    const handle = result.current.handle;
    act(() =>
      handle.acknowledged(
        handle.begin("{}", "hello", "t"),
        "42",
        true,
        admitted
      )
    );
    rerender("42");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(onTitle).toHaveBeenCalledWith("42", receipt.title);
    expect(result.current.configurationPending).toBe("local");
    expect(admitted).not.toHaveBeenCalled();
    expect(details.load).not.toHaveBeenCalled();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(result.current.configurationPending).toBeUndefined();
    expect(admitted).toHaveBeenCalledOnce();
    expect(details.invalidate).toHaveBeenCalledWith("42");
  } finally {
    vi.useRealTimers();
  }
});

it.each(["queued", "offline"] as const)(
  "recovers missing receipts through the %s detail without resubmitting",
  async (state) => {
    vi.useFakeTimers();
    try {
      const read = vi
        .spyOn(conversationService, "getFirstSubmission")
        .mockResolvedValue(null);
      const post = vi.spyOn(conversationService, "retryFirstSubmission");
      const confirm = vi.fn();
      const details = {
        load: vi.fn().mockResolvedValue({ conversation_id: 42 }),
        refresh: vi.fn().mockResolvedValue({ conversation_id: 42 }),
        invalidate: vi.fn(),
      };
      if (state === "offline")
        details.load.mockRejectedValueOnce(new Error("offline"));
      else details.load.mockResolvedValueOnce({ first_turn_pending: true });
      const { result, rerender } = renderHook((activeConversationId?: string) =>
        useFirstConversationSubmission({
          identity,
          entrypoint: "workbench",
          ready: true,
          canRestore: !activeConversationId,
          activeConversationId,
          conversationDetails: details,
          onTitle: vi.fn(),
        })
      );
      const { handle } = result.current;
      act(() =>
        handle.acknowledged(handle.begin("{}", "hello"), "42", true, confirm)
      );
      rerender("42");
      await act(async () => {
        await vi.advanceTimersByTimeAsync(500);
      });
      expect(details.invalidate).toHaveBeenCalledWith("42");
      expect(details.load).toHaveBeenCalledWith("42");
      expect(result.current.configurationPending).toBeTruthy();
      if (state === "offline") {
        expect(result.current.retryAvailable).toBe(true);
        await act(() => result.current.retry());
      } else {
        await act(async () => {
          await vi.advanceTimersByTimeAsync(1000);
        });
        expect(details.refresh).toHaveBeenCalledWith("42");
      }
      expect(result.current.configurationPending).toBeUndefined();
      expect(result.current.waiting).toBe(false);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(65_000);
      });
      expect(read).toHaveBeenCalledTimes(2);
      expect(window.location.search).toBe("?conversation_id=42");
      expect(sessionStorage.getItem(storageKey)).toBeNull();
      expect(confirm).not.toHaveBeenCalled();
      expect(post).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  }
);

it("keeps watching a queued receipt after a transient lookup failure", async () => {
  vi.useFakeTimers();
  try {
    const read = vi
      .spyOn(conversationService, "getFirstSubmission")
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce({ ...receipt, status: "queued" })
      .mockResolvedValueOnce(null)
      .mockResolvedValue(receipt);
    const confirm = vi.fn();
    const { result } = renderHook(() =>
      useFirstConversationSubmission({
        identity,
        entrypoint: "workbench",
        ready: true,
        canRestore: false,
        activeConversationId: "42",
        onTitle: vi.fn(),
      })
    );
    const { handle } = result.current;
    act(() =>
      handle.acknowledged(handle.begin("{}", "hello"), "42", true, confirm)
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1600);
    });
    expect(result.current.configurationPending).toBe("local");
    expect(confirm).not.toHaveBeenCalled();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(read).toHaveBeenCalledTimes(4);
    expect(confirm).toHaveBeenCalledOnce();
    expect(result.current.configurationPending).toBeUndefined();
  } finally {
    vi.useRealTimers();
  }
});

it("refreshes only a queued history without a local receipt", async () => {
  vi.useFakeTimers();
  try {
    const details = {
      load: vi
        .fn()
        .mockResolvedValueOnce({ first_turn_pending: true })
        .mockResolvedValue({}),
      refresh: vi.fn().mockResolvedValue({ first_turn_pending: false }),
      invalidate: vi.fn(),
    };
    const onTitle = vi.fn();
    const { result, rerender } = renderHook(
      (id: string) =>
        useFirstConversationSubmission({
          identity,
          entrypoint: "workbench",
          ready: true,
          canRestore: false,
          onTitle,
          activeConversationId: id,
          conversationDetails: details,
        }),
      { initialProps: "42" }
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(result.current.configurationPending).toBe("restoring");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(details.refresh).toHaveBeenCalledWith("42");
    expect(result.current.configurationPending).toBeUndefined();
    rerender("43");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(result.current.configurationPending).toBeUndefined();
    expect(details.refresh).toHaveBeenCalledTimes(1);
  } finally {
    vi.useRealTimers();
  }
});

it("keeps a failed history lookup read-only and retries the read without posting", async () => {
  const details = {
    load: vi
      .fn()
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValue({}),
    refresh: vi.fn(),
    invalidate: vi.fn(),
  };
  const retryPost = vi.spyOn(conversationService, "retryFirstSubmission");
  const { result } = renderHook(() =>
    useFirstConversationSubmission({
      identity,
      entrypoint: "workbench",
      ready: true,
      canRestore: false,
      onTitle: vi.fn(),
      activeConversationId: "42",
      conversationDetails: details,
    })
  );
  await waitFor(() => expect(result.current.retryAvailable).toBe(true));
  expect(result.current.configurationPending).toBe("restoring");
  await act(() => result.current.retry());
  await waitFor(() =>
    expect(result.current.configurationPending).toBeUndefined()
  );
  expect(details.invalidate).toHaveBeenCalledWith("42");
  expect(retryPost).not.toHaveBeenCalled();
});

it.each([true, false])(
  "retains metadata after stop and clears only staged model drafts (saved=%s)",
  async (saved) => {
    vi.spyOn(conversationService, "getFirstSubmission").mockResolvedValue({
      ...receipt,
      status: "stopped",
      configuration_saved: saved,
    });
    const confirm = vi.fn();
    const { result } = renderHook(() =>
      useFirstConversationSubmission({
        identity,
        entrypoint: "workbench",
        ready: true,
        canRestore: false,
        onTitle: vi.fn(),
        activeConversationId: "42",
      })
    );
    const handle = result.current.handle;
    act(() =>
      handle.acknowledged(handle.begin("{}", "hello", "t"), "42", true, confirm)
    );
    await waitFor(() => expect(result.current.retainLocalMetadata).toBe(true));
    expect(result.current.retainLocalScope).toBe(!saved);
    expect(confirm).toHaveBeenCalledTimes(saved ? 1 : 0);
  }
);

it("finishes the first draft after a second conversation starts without unlocking the second", async () => {
  let finish!: (value: typeof receipt) => void;
  const late = new Promise<typeof receipt>((resolve) => {
    finish = resolve;
  });
  vi.spyOn(conversationService, "getFirstSubmission")
    .mockReturnValueOnce(late)
    .mockResolvedValue({ ...receipt, conversation_id: 43, status: "queued" });
  const first = vi.fn(),
    second = vi.fn();
  const { result } = renderHook(() =>
    useFirstConversationSubmission({
      identity,
      entrypoint: "workbench",
      ready: true,
      canRestore: false,
      activeConversationId: "43",
      onTitle: vi.fn(),
    })
  );
  const handle = result.current.handle;
  act(() => {
    handle.acknowledged(handle.begin("{}", "hello", "a"), "42", true, first);
    handle.acknowledged(handle.begin("{}", "hello", "b"), "43", true, second);
  });
  await act(async () => finish(receipt));
  expect(window.location.search).toBe("?conversation_id=43");
  expect(first).toHaveBeenCalledOnce();
  expect(second).not.toHaveBeenCalled();
  expect(result.current.configurationPending).toBe("local");
  expect(JSON.parse(sessionStorage.getItem(storageKey)!).conversationId).toBe(
    "43"
  );
});

it("clears a restored first-turn failure only when that conversation continues", async () => {
  vi.spyOn(i18next, "t").mockReturnValue("Model unavailable");
  vi.spyOn(conversationService, "getFirstSubmission").mockResolvedValue({
    ...receipt,
    status: "failed",
    error_code: "model_unavailable",
  });
  const { result } = renderHook(() =>
    useFirstConversationSubmission({
      identity,
      entrypoint: "workbench",
      ready: true,
      canRestore: false,
      activeThreadId: "thread",
      activeConversationId: "42",
      onTitle: vi.fn(),
    })
  );
  const handle = result.current.handle;
  act(() => handle.acknowledged(handle.begin("{}", "hello"), "42", true));
  await waitFor(() =>
    expect(result.current.recoveryError).toBe("Model unavailable")
  );
  act(() => handle.continued("43"));
  expect(result.current.recoveryError).toBe("Model unavailable");
  act(() => handle.continued("42"));
  expect(result.current.recoveryError).toBeUndefined();
});

it("restores a stopped history from the server after leaving its local thread", async () => {
  vi.spyOn(conversationService, "getFirstSubmission").mockResolvedValue({
    ...receipt,
    status: "stopped",
  });
  const { result, rerender } = renderHook(
    (thread: string) =>
      useFirstConversationSubmission({
        identity,
        entrypoint: "workbench",
        ready: true,
        canRestore: false,
        onTitle: vi.fn(),
        activeThreadId: thread,
        activeConversationId: thread === "original" ? "42" : "43",
      }),
    { initialProps: "original" }
  );
  const handle = result.current.handle;
  act(() =>
    handle.acknowledged(
      handle.begin("{}", "hello", "original"),
      "42",
      true,
      vi.fn()
    )
  );
  await waitFor(() => expect(result.current.retainLocalMetadata).toBe(true));
  rerender("elsewhere");
  rerender("original");
  expect(result.current.retainLocalMetadata).toBeFalsy();
  expect(result.current.retainLocalScope).toBeFalsy();
});
