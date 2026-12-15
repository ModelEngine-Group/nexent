// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { getToolTypeForSkill, getKbParamNameForSkill } from "@/components/tool-config";
import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, expect, it, vi } from "vitest";
import { useIdataSpaces, useKnowledgeBasesForToolConfig } from "@/hooks/useKnowledgeBaseSelector";
import { fetchWithErrorHandling } from "@/services/api";

vi.mock("@/services/api", () => ({
  API_ENDPOINTS: { tool: { knowledgeOptions: "/api/tool/knowledge-options" } },
  fetchWithErrorHandling: vi.fn(),
}));
vi.mock("@/lib/auth", () => ({ getAuthHeaders: () => ({}), fetchWithAuth: vi.fn() }));
vi.mock("@/const/errorMessageI18n", () => ({ showErrorToUser: vi.fn() }));

const request = vi.mocked(fetchWithErrorHandling);
const serverUrl = "https://provider.invalid";
const binding = { agentId: 42, toolId: 9 };
const client = new QueryClient();
const wrapper = ({ children }: { children: React.ReactNode }) => (
  <QueryClientProvider client={client}>{children}</QueryClientProvider>
);
beforeEach(() => {
  client.clear();
  request.mockReset().mockImplementation(async () => Response.json([{ id: "kb", name: "Example" }]));
});

it.each(["dify_search", "idata_search"] as const)("loads %s datasets with only the draft binding", async (provider) => {
  request.mockImplementation(async () => Response.json([{ id: "kb", name: "Example", doc_count: 2, chunk_count: 5 }]));
  const { result, rerender } = renderHook((agentId) => useKnowledgeBasesForToolConfig(provider, {
    serverUrl, userId: "editor", knowledgeSpaceId: "space", saved: { ...binding, agentId },
  }), { wrapper, initialProps: 42 });
  await waitFor(() => expect(result.current.data?.[0]?.id).toBe("kb"));
  expect(result.current.data?.[0]).toMatchObject({ documentCount: 2, chunkCount: 5 });
  expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toEqual({
    agent_id: 42, tool_id: 9, provider, kind: "datasets", server_url: serverUrl,
    ...(provider === "idata_search" ? { provider_user: "editor", knowledge_space_id: "space" } : {}),
  });
  rerender(43);
  await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
});

it("uses saved iData credentials to list spaces and skips incomplete connections", async () => {
  const { result, rerender } = renderHook((enabled) =>
    useIdataSpaces(enabled, serverUrl, "editor", "", binding), { wrapper, initialProps: false });
  expect(request).not.toHaveBeenCalled();
  rerender(true);
  await waitFor(() => expect(result.current.data?.[0]?.name).toBe("Example"));
  expect(JSON.parse(String(request.mock.calls[0][1]?.body)).kind).toBe("spaces");
});

it.each([
  ["search-idata_1", "idata_search", "dataset_ids"],
  ["search-dify_1", "dify_search", "dataset_ids"],
  ["search-datamate_1", "datamate_search", "index_names"],
  ["search-knowledge-base", "datamate_search", "index_names"],
])("selects the linked provider and dataset field for %s", (name, provider, field) => {
  expect(getToolTypeForSkill(name, provider)).toBe(provider);
  expect(getKbParamNameForSkill(name, provider)).toBe(field);
  expect(getToolTypeForSkill(name)).toBe("knowledge_base_search");
});
