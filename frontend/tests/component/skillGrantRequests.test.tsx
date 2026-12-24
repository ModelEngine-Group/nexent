// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  createSkill,
  createSkillFromFile,
  updateSkillById,
} from "@/services/agentConfigService";
import type { GrantPayload } from "@/types/resourceGrant";

const request = vi.fn();
const grant: GrantPayload = {
  scope: "groups",
  items: [
    { group_id: 3, action: "edit" },
    { group_id: 7, action: "view" },
  ],
};

beforeEach(() => {
  request
    .mockReset()
    .mockImplementation(async () => Response.json({ skill_id: 19 }));
  vi.stubGlobal("fetch", request);
});
afterEach(() => vi.unstubAllGlobals());

it("creates a skill with different actions for the two groups", async () => {
  const result = await createSkill({ name: "handbook", grant });

  expect(result.success).toBe(true);
  const body = JSON.parse(request.mock.calls[0][1].body);
  expect(body.grant).toEqual(grant);
  expect(body).not.toHaveProperty("group_ids");
  expect(body).not.toHaveProperty("ingroup_permission");
});

it("omits grants on a content-only edit and sends an empty list on explicit clearing", async () => {
  const clear: GrantPayload = { scope: "groups", items: [] };
  expect((await updateSkillById(19, { description: "Revised" })).success).toBe(
    true
  );
  expect((await updateSkillById(19, { grant: clear })).success).toBe(true);

  expect(JSON.parse(request.mock.calls[0][1].body)).not.toHaveProperty("grant");
  expect(JSON.parse(request.mock.calls[1][1].body).grant).toEqual(clear);
});

it("sends grants with the uploaded skill package", async () => {
  const zip = new File(["archive"], "handbook.zip");
  const result = await createSkillFromFile("handbook", zip, false, grant);

  expect(result.success).toBe(true);
  const form = request.mock.calls[0][1].body as FormData;
  expect(form.get("file")).toEqual(zip);
  expect(JSON.parse(String(form.get("grant")))).toEqual(grant);
});
