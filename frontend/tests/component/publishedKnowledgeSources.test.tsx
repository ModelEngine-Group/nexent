// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { afterEach, expect, it, vi } from "vitest";
import {
  fetchCollaboratorCandidates,
  fetchPublishedAgentList,
} from "@/services/agentConfigService";

vi.mock("@/lib/auth", () => ({ getAuthHeaders: () => ({}) }));
vi.mock("@/services/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/api")>()),
  API_ENDPOINTS: {
    agent: {
      publishedList: "/agent/published_list",
      collaboratorCandidates: "/agent/collaborator_candidates",
    },
  },
}));
afterEach(() => vi.unstubAllGlobals());

it.each([
  undefined,
  { local: false, aidp: false },
  { local: true, aidp: false },
  { local: false, aidp: true },
])(
  "preserves published configuration flags without loading knowledge: %j",
  async (sources) => {
    const fetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => [
        {
          agent_id: 41,
          name: "agent",
          current_version_no: 3,
          knowledge_sources: sources,
        },
      ],
    });
    vi.stubGlobal("fetch", fetch);
    const result = await fetchPublishedAgentList();
    expect(result.success).toBe(true);
    expect(result.data[0]).toMatchObject({ id: "41", current_version_no: 3 });
    expect(result.data[0].knowledge_sources).toEqual(sources);
    expect(fetch).toHaveBeenCalledExactlyOnceWith("/agent/published_list", {
      headers: {},
    });
  }
);

it("reads collaborator cards through the dedicated endpoint", async () => {
  const candidate = {
    agent_id: 41,
    name: "agent",
    current_version_no: 3,
    version_name: null,
  };
  const fetch = vi.fn().mockResolvedValue({
    ok: true,
    json: async () => [candidate],
  });
  vi.stubGlobal("fetch", fetch);
  const { signal } = new AbortController();
  await expect(fetchCollaboratorCandidates(signal)).resolves.toEqual([
    { id: "41", name: "agent", current_version_no: 3, version_name: undefined },
  ]);
  expect(fetch).toHaveBeenCalledExactlyOnceWith(
    "/agent/collaborator_candidates",
    expect.objectContaining({ signal })
  );
});
