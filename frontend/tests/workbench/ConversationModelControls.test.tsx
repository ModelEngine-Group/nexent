// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { queryClient } from "@/lib/queryClient";
import {
  bindModelDrafts,
  patchModelDraft,
  readModelDraft,
} from "@/lib/conversationModelDrafts";
const api = vi.hoisted(() => ({
  getConversationModelSelection: vi.fn(),
  patchConversationModelSelection: vi.fn(),
}));
vi.mock("@/services/modelProfileService", () => api);
let selected = 2;
beforeEach(() => {
  vi.resetAllMocks();
  selected = 2;
  api.getConversationModelSelection.mockImplementation(async () => ({
    selected_model_id: selected,
    version: 4,
  }));
  api.patchConversationModelSelection.mockImplementation(
    async (_id, modelId) => ({
      selected_model_id: (selected = modelId),
      version: 5,
    })
  );
});
function Wrapper({ children }: { children: ReactNode }) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: { retry: false },
          mutations: { retry: false },
        },
      })
  );
  return (
    <App>
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    </App>
  );
}
import { useConversationModelControls } from "@/features/model-controls/useConversationModelControls";
import { rejectModelSelection } from "@/features/model-controls/rejectedSelection";
import type { ModelOption } from "@/app/newchat/ui/model-selector";

const models: ModelOption[] = [
  { id: "1", name: "A", profileSchemaVersion: 1 },
  { id: "2", name: "B", profileSchemaVersion: 1 },
];

it("refreshes only matching tab preferences after a save, without waiting for focus", async () => {
  const channel = Object.assign(new EventTarget(), { postMessage: vi.fn() });
  vi.stubGlobal("BroadcastChannel", class { constructor() { return channel; } });
  const client = queryClient;
  client.setQueryData(["currentUserInfo"], { user: { tenantId: "t", id: "u" } });
  const parameters = ["conversation-model-preferences", 321, 2];
  let finishInitial!: (result: { selected_model_id: number }) => void;
  api.getConversationModelSelection.mockReturnValueOnce(
    new Promise((resolve) => { finishInitial = resolve; })
  );
  const receive = (data: string) =>
    act(() => { channel.dispatchEvent(new MessageEvent("message", { data })); });
  const tab = renderHook(
    () => useConversationModelControls(models, "tab", "1", undefined, 321),
    { wrapper: ({ children }) => (
      <App><QueryClientProvider client={client}>{children}</QueryClientProvider></App>
    ) }
  );
  try {
    const scope = JSON.stringify(["t", "u", 321]);
    // Another tab saves while this tab is still opening the conversation.
    receive(scope);
    await act(async () => finishInitial({ selected_model_id: 1 }));
    await waitFor(() => expect(tab.result.current.canSend).toBe(true));
    expect(tab.result.current.snapshot).toEqual({ model_id: 2 });
    client.setQueryData(parameters, {});
    api.getConversationModelSelection.mockClear();
    selected = 1;
    receive(JSON.stringify(["t", "other", 321]));
    receive(JSON.stringify(["other", "u", 321]));
    receive(JSON.stringify(["t", "u", 322]));
    expect(api.getConversationModelSelection).not.toHaveBeenCalled();
    act(() => tab.result.current.onMenuOpenChange(true));
    receive(scope);
    expect(api.getConversationModelSelection).not.toHaveBeenCalled();
    expect(tab.result.current.canSend).toBe(false);
    let finish!: (result: { selected_model_id: number }) => void;
    api.getConversationModelSelection.mockReturnValueOnce(
      new Promise((resolve) => { finish = resolve; })
    );
    act(() => tab.result.current.onMenuOpenChange(false));
    expect(api.getConversationModelSelection).toHaveBeenCalledTimes(1);
    // A newer save wins even when the first read finishes last.
    receive(scope);
    await waitFor(() => expect(tab.result.current.snapshot).toEqual({ model_id: 1 }));
    await act(async () => finish({ selected_model_id: 2 }));
    expect(tab.result.current.snapshot).toEqual({ model_id: 1 });
    expect(tab.result.current.canSend).toBe(true);
    expect(client.getQueryState(parameters)?.isInvalidated).toBe(true);
    expect(channel.postMessage).not.toHaveBeenCalled();
    tab.unmount();
    receive(scope);
    expect(api.getConversationModelSelection).toHaveBeenCalledTimes(2);
  } finally {
    client.clear();
    vi.unstubAllGlobals();
  }
});

it("refreshes the saved selection on foreground before the next turn", async () => {
  const tab = () =>
    renderHook(
      () =>
        useConversationModelControls(models, "foreground", "1", undefined, 321),
      { wrapper: Wrapper }
    );
  const a = tab();
  const b = tab();
  await waitFor(() =>
    expect(a.result.current.canSend && b.result.current.canSend).toBe(true)
  );
  act(() => b.result.current.onModelChange("1"));
  await waitFor(() => expect(b.result.current.selectedModelId).toBe("1"));
  b.unmount();
  expect(a.result.current.snapshot).toEqual({ model_id: 2 });
  let resolve!: (result: { selected_model_id: number }) => void;
  api.getConversationModelSelection.mockClear().mockReturnValueOnce(
    new Promise((done) => {
      resolve = done;
    })
  );
  act(() => {
    document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new Event("focus"));
  });
  expect(api.getConversationModelSelection).toHaveBeenCalledTimes(1);
  expect(a.result.current.canSend).toBe(false);
  expect(a.result.current.selectedModelId).toBe("2");
  await act(async () => resolve({ selected_model_id: 1 }));
  await waitFor(() => expect(a.result.current.canSend).toBe(true));
  expect(a.result.current.snapshot).toEqual({ model_id: 1 });
  expect(api.patchConversationModelSelection).toHaveBeenCalledTimes(1);
});

it("does not replace a new selection with a late foreground response", async () => {
  const { result } = renderHook(
    () => useConversationModelControls(models, "late", "1", undefined, 322),
    { wrapper: Wrapper }
  );
  await waitFor(() => expect(result.current.canSend).toBe(true));
  let finish!: (result: { selected_model_id: number }) => void;
  api.getConversationModelSelection.mockReturnValueOnce(
    new Promise((done) => {
      finish = done;
    })
  );
  act(() => {
    window.dispatchEvent(new Event("focus"));
  });
  expect(api.getConversationModelSelection).toHaveBeenCalledTimes(2);
  act(() => result.current.onModelChange("1"));
  await waitFor(() => expect(result.current.selectedModelId).toBe("1"));
  await act(async () => finish({ selected_model_id: 2 }));
  await waitFor(() => expect(result.current.canSend).toBe(true));
  expect(result.current.snapshot).toEqual({ model_id: 1 });
});

it.each(["menu", "running"] as const)(
  "defers a foreground switch during %s and checks the model before sending",
  async (busy) => {
    const { result, rerender } = renderHook(
      (running) =>
        useConversationModelControls(
          models,
          "protected",
          "1",
          undefined,
          323,
          undefined,
          undefined,
          running
        ),
      { wrapper: Wrapper, initialProps: busy === "running" }
    );
    await waitFor(() => expect(result.current.canSend).toBe(true));
    if (busy === "menu") act(() => result.current.onMenuOpenChange(true));
    selected = 1;
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    expect(result.current.snapshot).toEqual({ model_id: 2 });
    expect(result.current.canSend).toBe(false);
    expect(api.getConversationModelSelection).toHaveBeenCalledTimes(1);
    if (busy === "menu") act(() => result.current.onMenuOpenChange(false));
    else rerender(false);
    await waitFor(() => expect(result.current.canSend).toBe(true));
    expect(result.current.snapshot).toEqual({ model_id: 1 });
    expect(api.getConversationModelSelection).toHaveBeenCalledTimes(2);
  }
);

it("blocks a failed foreground read without falling back or saving", async () => {
  const { result } = renderHook(
    () => useConversationModelControls(models, "offline", "1", undefined, 324),
    { wrapper: Wrapper }
  );
  await waitFor(() => expect(result.current.canSend).toBe(true));
  api.getConversationModelSelection.mockRejectedValueOnce(new Error("offline"));
  act(() => {
    window.dispatchEvent(new Event("focus"));
  });
  await waitFor(() =>
    expect(result.current.error).toBe("modelProfile.preferencesFailed")
  );
  expect(result.current.selectedModelId).toBe("2");
  expect(result.current.canSend).toBe(false);
  selected = 1;
  act(() => {
    window.dispatchEvent(new Event("focus"));
  });
  await waitFor(() => expect(result.current.canSend).toBe(true));
  expect(result.current.selectedModelId).toBe("1");
  expect(api.patchConversationModelSelection).not.toHaveBeenCalled();
});

it("SU-AC-01 selects a model without creating a second parameter state", () => {
  const { result } = renderHook(
    () => useConversationModelControls(models, "select"),
    { wrapper: Wrapper }
  );
  expect(result.current.snapshot).toEqual({ model_id: 1 });
  expect(result.current).not.toHaveProperty("modelParameterSettings");
  expect(result.current).not.toHaveProperty("deepThinking");
  act(() => result.current.onModelChange("2"));
  expect(result.current.snapshot).toEqual({ model_id: 2 });
});

function startFirstTurn(scope: string) {
  const options = [...models, { id: "3", name: "C" }];
  const hook = renderHook(
    ({ id, pending }) =>
      useConversationModelControls(options, scope, "1", undefined, id, pending),
    {
      wrapper: Wrapper,
      initialProps: {
        id: undefined as number | undefined,
        pending: undefined as "local" | "restoring" | undefined,
      },
    }
  );
  act(() => hook.result.current.onModelChange("2"));
  hook.rerender({ id: 701, pending: "local" });
  return hook;
}

it("keeps the selected first-turn model until its preferences are ready", async () => {
  const { result, rerender } = startFirstTurn("first-queued");
  act(() => {
    window.dispatchEvent(new Event("focus"));
  });
  expect(api.getConversationModelSelection).not.toHaveBeenCalled();
  expect(result.current.selectedModelId).toBe("2");
  expect(result.current.canSend).toBe(false);
  act(() => result.current.onModelChange("3"));
  expect(result.current.selectedModelId).toBe("2");
  expect(api.patchConversationModelSelection).not.toHaveBeenCalled();

  rerender({ id: 701, pending: undefined });
  expect(result.current.selectedModelId).toBe("2");
  expect(result.current.canSend).toBe(false);
  await waitFor(() => expect(result.current.canSend).toBe(true));
  expect(result.current.snapshot).toEqual({ model_id: 2 });
  expect(api.getConversationModelSelection).toHaveBeenCalledTimes(1);
  act(() => result.current.onModelChange("3"));
  await waitFor(() => expect(result.current.selectedModelId).toBe("3"));
  expect(api.patchConversationModelSelection).toHaveBeenCalledWith(701, 3);
  expect(result.current.snapshot).toEqual({ model_id: 3 });
});

it("acknowledges only saved parameters in the owning thread after a lost receipt", async () => {
  const thread = "receipt-missing";
  patchModelDraft(thread, 2, { enable_thinking: true, temperature: 0.7 }, []);
  bindModelDrafts(thread, 701);
  api.getConversationModelSelection.mockResolvedValue({
    selected_model_id: 2,
    model_parameter_preferences: {
      "2": { enable_thinking: true, temperature: 0.3 },
    },
  });
  const { result, rerender } = renderHook(
    (id) =>
      useConversationModelControls(
        models,
        "selection",
        "1",
        undefined,
        id,
        undefined,
        thread
      ),
    { wrapper: Wrapper, initialProps: 702 }
  );
  await waitFor(() => expect(result.current.canSend).toBe(true));
  expect(readModelDraft(thread, 2)).toEqual({
    enable_thinking: true,
    temperature: 0.7,
  });
  rerender(701);
  await waitFor(() => expect(result.current.canSend).toBe(true));
  expect(readModelDraft(thread, 2)).toEqual({ temperature: 0.7 });
});

it("retains a stopped first-turn choice without changing null inheritance in history", async () => {
  api.getConversationModelSelection.mockResolvedValue({
    selected_model_id: null,
  });
  const { result, rerender } = startFirstTurn("first-stopped");
  rerender({ id: 701, pending: undefined });
  await waitFor(() => expect(result.current.canSend).toBe(true));
  expect(result.current.error).toBeUndefined();
  expect(result.current.confirmModelSelection).toBeDefined();
  expect(result.current.selectedModelId).toBe("2");
  rerender({ id: 702, pending: "restoring" });
  expect(result.current.canSend).toBe(false);
  rerender({ id: 702, pending: undefined });
  await waitFor(() => expect(result.current.canSend).toBe(true));
  expect(result.current.selectedModelId).toBe("1");
  expect(result.current.confirmModelSelection).toBeUndefined();
  rerender({ id: 701, pending: undefined });
  expect(result.current.selectedModelId).toBe("2");
  expect(api.patchConversationModelSelection).not.toHaveBeenCalled();
});

it("commits a stopped first-turn selection only on the next send for its own conversation", async () => {
  api.getConversationModelSelection.mockResolvedValueOnce({
    selected_model_id: null,
  });
  const { result, rerender } = startFirstTurn("stopped-follow-up");
  rerender({ id: 701, pending: undefined });
  await waitFor(() => expect(result.current.canSend).toBe(true));
  const confirm = result.current.confirmModelSelection!;
  await confirm(702, 2);
  await confirm(701, 3);
  expect(api.patchConversationModelSelection).not.toHaveBeenCalled();
  await act(() => confirm(701, 2));
  expect(api.patchConversationModelSelection).toHaveBeenCalledExactlyOnceWith(
    701,
    2
  );
  await waitFor(() =>
    expect(result.current.confirmModelSelection).toBeUndefined()
  );
  expect(result.current.selectedModelId).toBe("2");
});

it("keeps a delayed follow-up bound to its original conversation after switching threads", async () => {
  api.getConversationModelSelection
    .mockResolvedValueOnce({ selected_model_id: null })
    .mockResolvedValue({ selected_model_id: 1 });
  const { result, rerender } = startFirstTurn("delayed-follow-up");
  rerender({ id: 701, pending: undefined });
  await waitFor(() => expect(result.current.canSend).toBe(true));
  const confirm = result.current.confirmModelSelection!;
  rerender({ id: 702, pending: undefined });
  await waitFor(() => expect(result.current.canSend).toBe(true));
  await act(() => confirm(701, 2));
  expect(api.patchConversationModelSelection).toHaveBeenCalledExactlyOnceWith(
    701,
    2
  );
  expect(result.current.selectedModelId).toBe("1");
});

it.each(["2", "3"])(
  "allows explicitly confirming model %s after first-turn preferences were not committed",
  async (choice) => {
    api.getConversationModelSelection.mockResolvedValueOnce({
      selected_model_id: null,
    });
    const { result, rerender } = startFirstTurn(`first-retry-${choice}`);
    rerender({ id: 701, pending: undefined });
    await waitFor(() => expect(result.current.canSend).toBe(true));
    expect(result.current.error).toBeUndefined();
    expect(api.patchConversationModelSelection).not.toHaveBeenCalled();
    act(() => result.current.onModelChange(choice));
    await waitFor(() => expect(result.current.canSend).toBe(true));
    expect(api.patchConversationModelSelection).toHaveBeenCalledWith(
      701,
      Number(choice)
    );
    expect(result.current.snapshot).toEqual({ model_id: Number(choice) });
  }
);

it("preserves the first-turn choice but blocks sending if preference restoration fails", async () => {
  api.getConversationModelSelection.mockRejectedValueOnce(new Error("offline"));
  const { result, rerender } = startFirstTurn("first-read-failed");
  rerender({ id: 701, pending: undefined });
  await waitFor(() =>
    expect(result.current.error).toBe("modelProfile.preferencesFailed")
  );
  expect(result.current.selectedModelId).toBe("2");
  expect(result.current.canSend).toBe(false);
  act(() => result.current.onModelChange("2"));
  await waitFor(() => expect(result.current.canSend).toBe(true));
  expect(result.current.selectedModelId).toBe("2");
  expect(api.getConversationModelSelection).toHaveBeenCalledTimes(2);
  expect(api.patchConversationModelSelection).not.toHaveBeenCalled();
});

it("never applies an unbound draft to a restoring history with null preferences", async () => {
  api.getConversationModelSelection.mockResolvedValue({
    selected_model_id: null,
  });
  const { result, rerender } = renderHook(
    ({ id, pending }) =>
      useConversationModelControls(
        models,
        "restored-null",
        "1",
        undefined,
        id,
        pending
      ),
    {
      wrapper: Wrapper,
      initialProps: {
        id: undefined as number | undefined,
        pending: undefined as "restoring" | undefined,
      },
    }
  );
  act(() => result.current.onModelChange("2"));
  rerender({ id: 703, pending: "restoring" });
  expect(api.getConversationModelSelection).not.toHaveBeenCalled();
  expect(result.current.selectedModelId).toBeUndefined();
  expect(result.current.canSend).toBe(false);
  rerender({ id: 703, pending: undefined });
  expect(result.current.selectedModelId).toBeUndefined();
  await waitFor(() => expect(result.current.canSend).toBe(true));
  expect(result.current.selectedModelId).toBe("1");
});

it("SU-AC-04 isolates selections by thread and keeps explicit choices through delayed defaults", () => {
  const { result, rerender } = renderHook(
    ({ scope }) => useConversationModelControls(models, scope, "1"),
    { initialProps: { scope: "a" }, wrapper: Wrapper }
  );
  act(() => result.current.onModelChange("2"));
  rerender({ scope: "a" });
  expect(result.current.selectedModelId).toBe("2");
  rerender({ scope: "b" });
  expect(result.current.selectedModelId).toBe("1");
  rerender({ scope: "a" });
  expect(result.current.selectedModelId).toBe("2");
});

it("SU-AC-05 rejects unavailable selections and never silently changes a removed explicit model", () => {
  const { result, rerender } = renderHook(
    ({ options }) => useConversationModelControls(options, "rejected"),
    { initialProps: { options: models }, wrapper: Wrapper }
  );
  act(() => rejectModelSelection(1));
  expect(result.current.canSend).toBe(false);
  act(() => result.current.onModelChange("2"));
  expect(result.current.canSend).toBe(true);
  rerender({ options: [models[0]] });
  expect(result.current.selectedModelId).toBe("2");
  expect(result.current.canSend).toBe(false);
  expect(result.current.snapshot).toBeUndefined();
  act(() => result.current.onModelChange("999"));
  expect(result.current.selectedModelId).toBe("2");
});

it.each(["agent", "workbench"])(
  "SU-AC-01 restores and saves selection through the shared preference API (%s)",
  async (mode) => {
    const { result, unmount } = renderHook(
      () => useConversationModelControls(models, mode, "1", undefined, 123),
      { wrapper: Wrapper }
    );
    expect(result.current.canSend).toBe(false);
    await waitFor(() => expect(result.current.selectedModelId).toBe("2"));
    expect(result.current.canSend).toBe(true);
    act(() => result.current.onModelChange("1"));
    await waitFor(() =>
      expect(api.patchConversationModelSelection).toHaveBeenCalledWith(123, 1)
    );
    await waitFor(() => expect(result.current.selectedModelId).toBe("1"));
    unmount();
    const restored = renderHook(
      () =>
        useConversationModelControls(
          models,
          `${mode}-refresh`,
          "2",
          undefined,
          123
        ),
      { wrapper: Wrapper }
    );
    await waitFor(() => expect(restored.result.current.canSend).toBe(true));
    expect(restored.result.current.selectedModelId).toBe("1");
  }
);

it("SU-AC-05 keeps server selection after CAS rejection and blocks running when restoration fails", async () => {
  api.patchConversationModelSelection.mockRejectedValueOnce(
    new Error("conflict")
  );
  const { result } = renderHook(
    () => useConversationModelControls(models, "conflict", "1", undefined, 123),
    { wrapper: Wrapper }
  );
  await waitFor(() => expect(result.current.selectedModelId).toBe("2"));
  act(() => result.current.onModelChange("1"));
  await waitFor(() =>
    expect(api.patchConversationModelSelection).toHaveBeenCalled()
  );
  await waitFor(() => expect(result.current.canSend).toBe(true));
  expect(result.current.selectedModelId).toBe("2");
  api.getConversationModelSelection.mockRejectedValueOnce(
    new Error("forbidden")
  );
  const failed = renderHook(
    () => useConversationModelControls(models, "denied", "1", undefined, 124),
    { wrapper: Wrapper }
  );
  await waitFor(() =>
    expect(api.getConversationModelSelection).toHaveBeenCalledWith(
      124,
      expect.anything()
    )
  );
  expect(failed.result.current.canSend).toBe(false);
});

it("SU-AC-03 restores an unsent thread selection after its UI unmounts", () => {
  const first = renderHook(
    () => useConversationModelControls(models, "unsent-return", "1"),
    { wrapper: Wrapper }
  );
  act(() => first.result.current.onModelChange("2"));
  first.unmount();
  const other = renderHook(
    () => useConversationModelControls(models, "unsent-other", "1"),
    { wrapper: Wrapper }
  );
  expect(other.result.current.selectedModelId).toBe("1");
  other.unmount();
  const restored = renderHook(
    () => useConversationModelControls(models, "unsent-return", "1"),
    { wrapper: Wrapper }
  );
  expect(restored.result.current.selectedModelId).toBe("2");
  expect(api.patchConversationModelSelection).not.toHaveBeenCalled();
});

it("SU-AC-04 exposes a recovery message for an unavailable saved selection", async () => {
  api.getConversationModelSelection.mockResolvedValueOnce({
    selected_model_id: 999,
    version: 4,
  });
  const { result } = renderHook(
    () =>
      useConversationModelControls(
        models,
        "invalid-saved",
        "1",
        undefined,
        125
      ),
    { wrapper: Wrapper }
  );
  await waitFor(() =>
    expect(result.current.error).toBe("modelProfile.modelUnavailable")
  );
  expect(result.current.canSend).toBe(false);
  expect(result.current.selectedModelId).toBe("999");
});

it.each(["unavailable", "not_detected"])(
  "AC-FIX-03 requires a manual choice for a new %s outlet and keeps it across remounts",
  (status) => {
    const options: ModelOption[] = [
      {
        id: "42",
        name: "Explicit",
        profileSchemaVersion: 1,
        connectStatus: status,
      },
    ];
    const scope = `manual-${status}`;
    const first = renderHook(
      () => useConversationModelControls(options, scope),
      { wrapper: Wrapper }
    );
    expect(first.result.current.selectedModelId).toBeUndefined();
    expect(first.result.current.canSend).toBe(false);
    act(() => first.result.current.onModelChange("42"));
    expect(first.result.current.canSend).toBe(true);
    expect(first.result.current.snapshot).toEqual({ model_id: 42 });
    first.unmount();
    const restored = renderHook(
      () => useConversationModelControls(options, scope),
      { wrapper: Wrapper }
    );
    expect(restored.result.current.selectedModelId).toBe("42");
    expect(restored.result.current.canSend).toBe(true);
    expect(options[0].connectStatus).toBe(status);
  }
);

it.each(["agent", "workbench"])(
  "AC-FIX-03 restores an explicitly saved failed selection for %s",
  async (mode) => {
    const options: ModelOption[] = [
      {
        id: "2",
        name: "Saved",
        profileSchemaVersion: 1,
        connectStatus: "unavailable",
      },
    ];
    const { result } = renderHook(
      () =>
        useConversationModelControls(
          options,
          `saved-failed-${mode}`,
          undefined,
          undefined,
          123
        ),
      { wrapper: Wrapper }
    );
    await waitFor(() => expect(result.current.selectedModelId).toBe("2"));
    expect(result.current.canSend).toBe(true);
    expect(result.current.snapshot).toEqual({ model_id: 2 });
    expect(options[0].connectStatus).toBe("unavailable");
  }
);

it("AC-D1/AC-D2 prefers the tenant default over list order and keeps a later manual choice", () => {
  const options = models.map((model) => ({
    ...model,
    connectStatus: "available",
  }));
  const { result, rerender } = renderHook(
    ({ defaultId }: { defaultId?: string }) =>
      useConversationModelControls(
        options,
        "tenant-default-regression",
        defaultId
      ),
    {
      initialProps: { defaultId: undefined as string | undefined },
      wrapper: Wrapper,
    }
  );
  expect(result.current.snapshot).toEqual({ model_id: 1 });
  rerender({ defaultId: "2" });
  expect(result.current.snapshot).toEqual({ model_id: 2 });
  act(() => result.current.onModelChange("1"));
  rerender({ defaultId: "2" });
  expect(result.current.snapshot).toEqual({ model_id: 1 });
});

it("AC-D2 falls back to the existing automatic policy when the tenant default is absent", () => {
  const { result } = renderHook(
    () => useConversationModelControls(models, "missing-tenant-default", "999"),
    { wrapper: Wrapper }
  );
  expect(result.current.snapshot).toEqual({ model_id: 1 });
});
