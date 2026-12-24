// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, it, vi } from "vitest";
import { fetchWithAuth } from "@/lib/auth";
import { fetchCommunityMcpCards } from "@/services/mcpToolsService";

vi.mock("@/lib/auth", () => ({ fetchWithAuth: vi.fn() }));
vi.mock("@/services/api", () => ({
  API_ENDPOINTS: { mcpTools: { communityList: "/api/mcp-tools/community/list" } },
}));

it("sends grouped selectors with pagination and removes them when cleared", async () => {
  const fetch = vi.mocked(fetchWithAuth);
  fetch.mockImplementation(async () =>
    Response.json({ status: "success", data: { items: [], total: 0 } })
  );
  const groups = [
    { definition_id: 2, value_ids: [7, 8] },
    { definition_id: 4, value_ids: [9] },
  ];
  for (const predicates of [groups, []]) {
    await fetchCommunityMcpCards({ page: 2, limit: 12, tag_predicates: predicates });
    const url = new URL(String(fetch.mock.calls.at(-1)?.[0]), "http://localhost");
    expect(url.searchParams.get("page")).toBe("2");
    expect(url.searchParams.has("tag")).toBe(false);
    expect(url.searchParams.get("tag_predicates")).toBe(
      predicates.length ? JSON.stringify(predicates) : null
    );
  }
});
