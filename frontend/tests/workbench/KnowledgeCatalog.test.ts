// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { afterEach, expect, it, vi } from "vitest";
import knowledgeBaseService from "@/services/knowledgeBaseService";

vi.mock("@/lib/auth", () => ({
  getAuthHeaders: () => ({ Authorization: "Bearer fixture" }),
  fetchWithAuth: (...args: Parameters<typeof fetch>) =>
    globalThis.fetch(...args),
}));
vi.mock("@/lib/logger", () => ({
  default: { log: vi.fn(), error: vi.fn(), warn: vi.fn(), info: vi.fn() },
}));
afterEach(() => vi.unstubAllGlobals());

it("a failed health probe cannot become a successful empty Workbench catalog", async () => {
  vi.spyOn(knowledgeBaseService, "checkHealth").mockResolvedValue(false);
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  await expect(
    knowledgeBaseService.getKnowledgeBasesInfo(
      false,
      false,
      null,
      null,
      undefined,
      { strict: true }
    )
  ).rejects.toThrow("unavailable");
  expect(fetch).not.toHaveBeenCalled();
});
it("an unauthorized catalog response cannot clear Workbench selections", async () => {
  vi.spyOn(knowledgeBaseService, "checkHealth").mockResolvedValue(true);
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(new Response("{}", { status: 403 }))
  );
  await expect(
    knowledgeBaseService.getKnowledgeBasesInfo(
      false,
      false,
      null,
      null,
      undefined,
      { strict: true }
    )
  ).rejects.toThrow("unavailable");
});
it("keeps tenant-wide scope on creation and catalog refresh", async () => {
  vi.spyOn(knowledgeBaseService, "checkHealth").mockResolvedValue(true);
  const summary = { ingroup_permission: "READ_ONLY", group_ids: [] };
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(
      Response.json({ ...summary, id: "kb", status: "success" })
    )
    .mockResolvedValueOnce(
      Response.json({
        indices: ["kb"],
        indices_info: [
          {
            ...summary,
            name: "kb",
            grant_scope: "all",
            permission: "READ_ONLY",
          },
        ],
      })
    );
  vi.stubGlobal("fetch", fetch);
  const created = await knowledgeBaseService.createKnowledgeBase({
    name: "kb",
    description: "",
    embeddingModelId: 1,
    grant: { scope: "all", items: [] },
  });
  expect(created).toMatchObject({ grant_scope: "all", permission: "CREATOR" });
  const result = await knowledgeBaseService.getKnowledgeBasesInfo(true, false);
  expect(result.knowledgeBases[0]).toMatchObject({
    grant_scope: "all",
    permission: "READ_ONLY",
  });
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("UT-FE-WB-037 retains batched display tags without per-card assignment requests", async () => {
  vi.spyOn(knowledgeBaseService, "checkHealth").mockResolvedValue(true);
  const fetch = vi.fn().mockResolvedValue(
    new Response(
      JSON.stringify({
        indices: ["index-a", "index-b", "index-c"],
        indices_info: [
          {
            name: "index-a",
            knowledge_id: 1,
            tags: ["Finance", "Search"],
            description:
              "<p>Approval workflow</p>\n\n<p>Supporting documents</p>",
            stats: {},
          },
          { name: "index-b", description: " ", stats: {} },
          { name: "index-c", stats: {} },
        ],
      })
    )
  );
  vi.stubGlobal("fetch", fetch);
  const result = await knowledgeBaseService.getKnowledgeBasesInfo(
    false,
    false,
    null,
    null,
    undefined,
    { strict: true }
  );
  expect(result.knowledgeBases[0].tags).toEqual(["Finance", "Search"]);
  expect(result.knowledgeBases.map(({ description }) => description)).toEqual([
    "Approval workflow\n\nSupporting documents",
    null,
    null,
  ]);
  expect(fetch).toHaveBeenCalledTimes(1);
});
