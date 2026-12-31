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

it("accepts a deferred deletion without waiting, polling or releasing quota", async () => {
  vi.useFakeTimers();
  const fetch = vi
    .fn()
    .mockResolvedValue(
      Response.json({ status: "pending", knowledge_id: 90 }, { status: 202 })
    );
  vi.stubGlobal("fetch", fetch);
  const result = knowledgeBaseService.deleteKnowledgeBase("kb");
  await vi.advanceTimersByTimeAsync(120_000);
  await expect(result).resolves.toEqual({
    status: "pending",
    knowledge_id: 90,
  });
  expect(fetch).toHaveBeenCalledExactlyOnceWith(
    API_ENDPOINTS.knowledgeBase.indexDetail("kb"),
    expect.objectContaining({ method: "DELETE" })
  );
  expect(emitQuotaUsageChanged).not.toHaveBeenCalled();
});

it("updates quota on confirmed synchronous deletion", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(Response.json({ status: "success" }))
  );
  await expect(knowledgeBaseService.deleteKnowledgeBase("kb")).resolves.toEqual(
    { status: "success" }
  );
  expect(emitQuotaUsageChanged).toHaveBeenCalledOnce();
});

it.each([
  [202, { status: "pending" }],
  [202, { status: "pending", knowledge_id: -1 }],
  [202, { status: "success" }],
  [200, { status: "pending", knowledge_id: 1 }],
  [409, { code: "060109", message: "Blocked" }],
] as const)(
  "rejects an invalid or failed receipt %i %j",
  async (status, body) => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(Response.json(body, { status }))
    );
    await expect(
      knowledgeBaseService.deleteKnowledgeBase("kb")
    ).rejects.toThrow();
    expect(emitQuotaUsageChanged).not.toHaveBeenCalled();
  }
);

it("never interprets a malformed status list as completed deletion", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({})));
  await expect(knowledgeBaseService.getActiveDeletions()).rejects.toThrow();
});
