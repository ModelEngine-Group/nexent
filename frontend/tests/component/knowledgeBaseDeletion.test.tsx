// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { afterEach, expect, it, vi } from "vitest";
import { API_ENDPOINTS } from "@/services/api";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import { emitQuotaUsageChanged } from "@/lib/quotaEvents";

vi.mock("@/lib/quotaEvents", () => ({ emitQuotaUsageChanged: vi.fn() }));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  vi.clearAllMocks();
});

it("submits once and waits for the authenticated deletion receipt before announcing completion", async () => {
  vi.useFakeTimers();
  const onPending = vi.fn();
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json({ status: "pending", knowledge_id: 90 }, { status: 202 }))
    .mockResolvedValueOnce(Response.json({ status: "pending", phase: "metadata_pending" }))
    .mockResolvedValueOnce(Response.json({ status: "success" }));
  vi.stubGlobal("fetch", fetch);

  const completion = knowledgeBaseService.deleteKnowledgeBase("kb", onPending);
  await vi.advanceTimersByTimeAsync(0);
  expect(onPending).toHaveBeenCalledOnce();
  expect(emitQuotaUsageChanged).not.toHaveBeenCalled();

  await vi.advanceTimersByTimeAsync(4_000);
  await expect(completion).resolves.toBeUndefined();
  expect(emitQuotaUsageChanged).toHaveBeenCalledOnce();
  expect(fetch.mock.calls.filter(([, init]) => init.method === "DELETE")).toHaveLength(1);
  expect(fetch.mock.calls.slice(1).map(([url]) => url)).toEqual([
    API_ENDPOINTS.knowledgeBase.deletionStatus("kb", 90),
    API_ENDPOINTS.knowledgeBase.deletionStatus("kb", 90),
  ]);
});

it("recovers confirmation after a transient network error", async () => {
  vi.useFakeTimers();
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json({ status: "pending", knowledge_id: 90 }, { status: 202 }))
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce(Response.json({ status: "success" }));
  vi.stubGlobal("fetch", fetch);
  const completion = knowledgeBaseService.deleteKnowledgeBase("kb");
  await vi.advanceTimersByTimeAsync(4_000);
  await expect(completion).resolves.toBeUndefined();
  expect(emitQuotaUsageChanged).toHaveBeenCalledOnce();
});

it("returns blocked without publishing quota or deletion success", async () => {
  vi.useFakeTimers();
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json({ status: "pending", knowledge_id: 91 }, { status: 202 }))
    .mockResolvedValueOnce(Response.json({ status: "blocked", phase: "files", reason: "authorization" }));
  vi.stubGlobal("fetch", fetch);
  const completion = knowledgeBaseService.deleteKnowledgeBase("kb");
  await vi.advanceTimersByTimeAsync(2_000);
  await expect(completion).resolves.toBe("blocked");
  expect(emitQuotaUsageChanged).not.toHaveBeenCalled();
});
