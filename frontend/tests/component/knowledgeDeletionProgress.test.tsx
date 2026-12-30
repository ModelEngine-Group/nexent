// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, expect, it, vi } from "vitest";
import { useKnowledgeDeletions } from "@/hooks/knowledge/useKnowledgeDeletions";
import { emitQuotaUsageChanged } from "@/lib/quotaEvents";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import knowledgeBasePollingService from "@/services/knowledgeBasePollingService";

const warning = vi.hoisted(() => vi.fn());
const user = vi.hoisted(() => ({ tenantId: "tenant", id: "editor" }));
vi.mock("@/lib/quotaEvents", () => ({ emitQuotaUsageChanged: vi.fn() }));
vi.mock("@/services/knowledgeBaseService", () => ({
  default: { getActiveDeletions: vi.fn(), getAllFiles: vi.fn() },
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user }),
}));
vi.mock("antd", () => ({ App: { useApp: () => ({ message: { warning } }) } }));

const blocked = {
  knowledge_id: 91,
  index_name: "index",
  display_name: "Knowledge 91",
  status: "blocked" as const,
};
const getActive = vi.mocked(knowledgeBaseService.getActiveDeletions);
function setup() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = renderHook(useKnowledgeDeletions, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
  return { ...view, client };
}

beforeEach(() => {
  user.id = "editor";
  getActive.mockReset();
  vi.clearAllMocks();
});

it("warns once when blocked and updates quota once when the receipt disappears", async () => {
  getActive.mockResolvedValue([blocked]);
  const { client } = setup();
  await waitFor(() => expect(warning).toHaveBeenCalledOnce());
  await act(() => client.invalidateQueries());
  expect(warning).toHaveBeenCalledOnce();
  expect(emitQuotaUsageChanged).not.toHaveBeenCalled();
  getActive.mockResolvedValue([]);
  await act(() => client.invalidateQueries());
  await waitFor(() => expect(emitQuotaUsageChanged).toHaveBeenCalledOnce());
});

it("isolates pending deletions by user", async () => {
  getActive
    .mockResolvedValueOnce([{ ...blocked, status: "pending" }])
    .mockResolvedValue([]);
  const { result, rerender } = setup();
  await waitFor(() => expect(result.current.deletions).toHaveLength(1));
  user.id = "viewer";
  rerender();
  await waitFor(() => expect(result.current.deletions).toEqual([]));
  expect(emitQuotaUsageChanged).not.toHaveBeenCalled();
});

it("refreshes quota for cleanup that finishes before the first status read", async () => {
  getActive.mockResolvedValue([]);
  const { result } = setup();
  await waitFor(() => expect(result.current.deletions).toEqual([]));
  act(() => result.current.trackDeletions([91]));
  await waitFor(() => expect(emitQuotaUsageChanged).toHaveBeenCalledOnce());
  expect(getActive).toHaveBeenCalledTimes(2);
});

it("aborts an in-flight document poll and ignores a late response after deletion", async () => {
  vi.useFakeTimers();
  const update = vi.fn();
  window.addEventListener("documentsUpdated", update);
  let finish!: () => void;
  const request = vi.mocked(knowledgeBaseService.getAllFiles);
  request.mockReturnValueOnce(
    new Promise((resolve) => {
      finish = () => resolve([]);
    })
  );
  try {
    knowledgeBasePollingService.setActiveKnowledgeBase("removed");
    knowledgeBasePollingService.startDocumentStatusPolling("removed");
    await vi.advanceTimersByTimeAsync(3000);
    expect(request).toHaveBeenCalledOnce();
    const signal = request.mock.calls[0][2];

    knowledgeBasePollingService.stopDocumentPolling("removed");
    expect(signal?.aborted).toBe(true);
    finish();
    await vi.advanceTimersByTimeAsync(3000);
    expect(request).toHaveBeenCalledOnce();
    expect(update).not.toHaveBeenCalled();
    expect(emitQuotaUsageChanged).not.toHaveBeenCalled();
  } finally {
    knowledgeBasePollingService.setActiveKnowledgeBase(null);
    window.removeEventListener("documentsUpdated", update);
    vi.useRealTimers();
  }
});
