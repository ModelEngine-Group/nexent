// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { afterEach, describe, expect, it, vi } from "vitest";
import { clearAgentNewMark, fetchAgentList } from "@/services/agentConfigService";

vi.mock("@/lib/auth", () => ({ getAuthHeaders: () => ({}) }));

describe("UT-FE-015 Agent NEW status", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("maps the NEW flag on real agents and clears only the selected agent", async () => {
    const request = vi.fn()
      .mockResolvedValueOnce(Response.json([
        { agent_id: 17, name: "new", is_new: true },
        { agent_id: 18, name: "existing" },
      ]))
      .mockResolvedValueOnce(Response.json({}));
    vi.stubGlobal("fetch", request);
    const list = await fetchAgentList();
    expect(list.success).toBe(true);
    expect(list.data).toMatchObject([{ id: "17", is_new: true }, { id: "18", is_new: false }]);
    expect(request).toHaveBeenCalledTimes(1);
    expect((await clearAgentNewMark(list.data[0].id)).success).toBe(true);
    expect(request).toHaveBeenLastCalledWith(expect.stringMatching(/\/agent\/clear_new\/17$/), expect.objectContaining({ method: "PUT" }));
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("does not report a rejected NEW mark update as successful", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 403 })));
    expect(await clearAgentNewMark(17)).toMatchObject({ success: false, data: null });
  });
});
