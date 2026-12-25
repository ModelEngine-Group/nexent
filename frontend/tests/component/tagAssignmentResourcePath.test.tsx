// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { beforeEach, expect, it, vi } from "vitest";
import { tagManagementApi } from "@/services/tagManagementService";

const transport = vi.hoisted(() => vi.fn());
vi.mock("@/lib/auth", () => ({ getAuthHeaders: () => ({}) }));
vi.mock("@/services/api", () => ({
  API_BASE_URL: "/api",
  fetchWithErrorHandling: transport,
}));

beforeEach(() => {
  transport.mockReset();
  transport.mockResolvedValue({
    json: async () => ({ assignment_count: 0, assignments: [] }),
  });
});

it("sends document paths in the document_id query parameter", async () => {
  const resourceId = "knowledge_base/2026-report.pdf";

  await tagManagementApi.getAssignments("knowledge_document", resourceId, {
    provider: "local",
    knowledgeBaseId: "kb-1",
  });

  const url = new URL(transport.mock.calls[0][0], "http://localhost");
  expect(url.pathname).toBe("/api/tag-libraries/documents/assignments");
  expect(url.searchParams.get("document_id")).toBe(resourceId);
  expect(url.searchParams.get("provider")).toBe("local");
  expect(url.searchParams.get("knowledge_base_id")).toBe("kb-1");
});

it("preserves reserved characters in document IDs", async () => {
  const resourceId = "knowledge base/a?b&c#d.pdf";
  await tagManagementApi.getAssignments("knowledge_document", resourceId);
  const url = new URL(transport.mock.calls[0][0], "http://localhost");
  expect(url.searchParams.get("document_id")).toBe(resourceId);
  expect(url.hash).toBe("");
});
