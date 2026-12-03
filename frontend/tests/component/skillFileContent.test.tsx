// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { afterEach, expect, it, vi } from "vitest";
import { API_BASE_URL } from "@/services/api";
import { fetchSkillFileContent } from "@/services/agentConfigService";

afterEach(() => vi.unstubAllGlobals());

it.each([
  ["SKILL.md", "SKILL.md"],
  ["references/examples/guide.md", "references/examples/guide.md"],
  ["references/中文 guide.md", "references/%E4%B8%AD%E6%96%87%20guide.md"],
])("fetches %s with the correct URL path", async (filePath, encodedPath) => {
  const content = { status: "readable", content: "Guide", encoding: "utf-8" };
  const fetchMock = vi.fn().mockResolvedValue(Response.json(content));
  vi.stubGlobal("fetch", fetchMock);

  await expect(fetchSkillFileContent("demo", filePath)).resolves.toEqual(
    content
  );
  expect(fetchMock).toHaveBeenCalledWith(
    `${API_BASE_URL}/skills/demo/files/${encodedPath}`,
    expect.objectContaining({ headers: expect.any(Object) })
  );
});

it("reports an unsupported file preview", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(new Response(null, { status: 415 }))
  );

  await expect(
    fetchSkillFileContent("demo", "references/image.png")
  ).resolves.toEqual({ status: "unsupported", content: "" });
});
