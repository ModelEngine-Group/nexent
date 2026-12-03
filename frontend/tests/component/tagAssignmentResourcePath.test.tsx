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

it("keeps document path separators readable for the gateway", async () => {
  const resourceId = "knowledge_base/2026-report.pdf";

  await tagManagementApi.getAssignments("knowledge_document", resourceId, {
    provider: "local",
    knowledgeBaseId: "kb-1",
  });

  const url = String(transport.mock.calls[0][0]);
  expect(url).toContain("/assignments/knowledge_document/knowledge_base/2026-report.pdf");
  expect(url.toLowerCase()).not.toContain("%2f");
});

it("still escapes other reserved characters inside each segment", async () => {
  await tagManagementApi.getAssignments("knowledge_document", "knowledge base/a?b.pdf");

  const url = String(transport.mock.calls[0][0]);
  expect(url).toContain("/assignments/knowledge_document/knowledge%20base/a%3Fb.pdf");
});
