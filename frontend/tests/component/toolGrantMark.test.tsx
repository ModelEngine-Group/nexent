// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchToolList, useToolList } from "@/hooks/agent/useToolList";
import {
  getToolRemovalWarningKey,
  isMcpGrantMissing,
} from "@/lib/mcpToolGrant";
import { getResourceNotVisibleMessage } from "@/lib/resourceBindingError";
import { fetchTools } from "@/services/agentConfigService";
import { ApiError } from "@/services/api";
import en from "@/public/locales/en/common.json";
import zh from "@/public/locales/zh/common.json";
import type { Tool } from "@/types/agentConfig";

/** A tool row as the tool list endpoint returns it. */
function served(tool_id: number, extra: Record<string, unknown> = {}) {
  return {
    tool_id,
    name: `tool_${tool_id}`,
    source: "mcp",
    usage: "charts",
    description: `Details of tool_${tool_id}`,
    params: [],
    is_available: true,
    ...extra,
  };
}

/** A tool as an Agent detail returns it: it never carries the mark. */
function bound(id: string, extra: Partial<Tool> = {}): Tool {
  return { id, name: `tool_${id}`, description: "", initParams: [], ...extra };
}

function serveTools(rows: unknown[]) {
  const request = vi.fn().mockResolvedValue(Response.json(rows));
  vi.stubGlobal("fetch", request);
  return request;
}

function setup() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return { client, wrapper };
}

afterEach(() => vi.unstubAllGlobals());

describe("tool list response", () => {
  it("marks a tool only when the server reports that its grant is missing", async () => {
    const request = serveTools([
      served(1, { mcp_grant_missing: true }),
      served(2, { mcp_grant_missing: false }),
      served(3),
      served(4, { mcp_grant_missing: "true" }),
    ]);

    const result = await fetchTools();

    expect(request).toHaveBeenCalledWith(
      expect.stringMatching(/\/tool\/list\?schema_version=2$/),
      expect.anything()
    );
    const marks = result.data?.map(
      (tool: { id: string; mcp_grant_missing?: boolean }) => [
        tool.id,
        tool.mcp_grant_missing,
      ]
    );
    expect(marks).toEqual([
      ["1", true],
      ["2", false],
      ["3", false],
      ["4", false],
    ]);
  });

  it("does not look like an empty list when the tool list cannot be read", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response("denied", { status: 500 }))
    );

    const result = await fetchTools();

    // An empty list would make every tool look granted.
    expect(result.success).toBe(false);
    await expect(fetchToolList()).rejects.toThrow(
      "agentConfig.tools.fetchFailed"
    );
  });
});

describe("useToolList", () => {
  it("keeps a tool of a service without a grant for display and does not offer it", async () => {
    serveTools([served(1, { mcp_grant_missing: true }), served(2)]);
    const { result } = renderHook(() => useToolList(), setup());

    await waitFor(() => expect(result.current.tools).toHaveLength(2));

    // `availableTools` feeds the selected list, `selectableTools` every picker.
    expect(result.current.availableTools.map((tool) => tool.id)).toEqual([
      "1",
      "2",
    ]);
    expect(result.current.selectableTools.map((tool) => tool.id)).toEqual([
      "2",
    ]);
  });

  it("refuses a tool whose mark is known only from the tool list", async () => {
    serveTools([served(1, { mcp_grant_missing: true }), served(2)]);
    const { result } = renderHook(() => useToolList(), setup());

    await waitFor(() => expect(result.current.tools).toHaveLength(2));

    // An Agent detail carries no mark, so the tool list decides.
    expect(result.current.isUserSelectable(bound("1"))).toBe(false);
    expect(result.current.isUserSelectable(bound("2"))).toBe(true);
    // A tool the list does not know is judged by the object itself.
    expect(result.current.isUserSelectable(bound("9"))).toBe(true);
    expect(
      result.current.isUserSelectable(bound("9", { mcp_grant_missing: true }))
    ).toBe(false);
  });

  it("keeps the other reasons for refusing a tool", async () => {
    // The second row is blocked by an administrator, the third is not
    // selectable. An Agent detail carries neither flag, only the list does.
    serveTools([
      served(1),
      served(2, { blocked_by_denylist: true }),
      served(3, { is_user_selectable: false }),
    ]);
    const { result } = renderHook(() => useToolList(), setup());

    await waitFor(() => expect(result.current.tools).toHaveLength(3));

    expect(result.current.selectableTools.map((tool) => tool.id)).toEqual([
      "1",
    ]);
    expect(result.current.isUserSelectable(bound("2"))).toBe(false);
    expect(result.current.isUserSelectable(bound("3"))).toBe(false);

    // The list decides when it knows the tool, as it does for the grant mark.
    expect(
      result.current.isUserSelectable(bound("1", { blocked_by_denylist: true }))
    ).toBe(true);
    // A tool the list does not know is judged by the object itself.
    expect(
      result.current.isUserSelectable(bound("9", { blocked_by_denylist: true }))
    ).toBe(false);
    expect(
      result.current.isUserSelectable(bound("9", { is_user_selectable: false }))
    ).toBe(false);
  });
});

describe("refusal to bind a resource without a grant", () => {
  const t = (key: string) => key;

  it("names the reason for the code of the shared request helper", () => {
    expect(
      getResourceNotVisibleMessage(
        new ApiError("resource_not_visible", "Request failed: 400"),
        t
      )
    ).toBe("resourceGrant.bindingRefused");
  });

  it("names the reason for the code inside the detail of the repository import", () => {
    const error = Object.assign(new Error("Failed to import agent"), {
      status: 400,
      detail: { code: "resource_not_visible" },
    });
    expect(getResourceNotVisibleMessage(error, t)).toBe(
      "resourceGrant.bindingRefused"
    );
  });

  it("leaves every other error to the caller", () => {
    expect(
      getResourceNotVisibleMessage(
        new ApiError("resource_blocked", "Request failed: 400"),
        t
      )
    ).toBeNull();
    expect(
      getResourceNotVisibleMessage(new ApiError(400, "Validation failed"), t)
    ).toBeNull();
    expect(getResourceNotVisibleMessage(new Error("failed"), t)).toBeNull();
    expect(getResourceNotVisibleMessage("failed", t)).toBeNull();
    expect(getResourceNotVisibleMessage(null, t)).toBeNull();
  });

  it("has a text in every language", () => {
    for (const locale of [zh, en]) {
      expect(locale.resourceGrant.bindingRefused).toEqual(
        expect.stringMatching(/\S+/)
      );
    }
  });
});

describe("tool grant helpers", () => {
  it("reads the mark strictly", () => {
    expect(isMcpGrantMissing({ mcp_grant_missing: true })).toBe(true);
    expect(isMcpGrantMissing({ mcp_grant_missing: false })).toBe(false);
    expect(isMcpGrantMissing({})).toBe(false);
  });

  it("names the warning of a tool that cannot be added again after removal", () => {
    // An administrator's block is the stronger reason and is named first.
    expect(
      getToolRemovalWarningKey(
        bound("1", { blocked_by_denylist: true, mcp_grant_missing: true })
      )
    ).toBe("resourceDenylist.removeWarning");
    expect(
      getToolRemovalWarningKey(bound("1", { blocked_by_denylist: true }))
    ).toBe("resourceDenylist.removeWarning");
    expect(
      getToolRemovalWarningKey(bound("1", { mcp_grant_missing: true }))
    ).toBe("toolPool.mcpGrantMissingRemoveWarning");
    expect(
      getToolRemovalWarningKey(bound("1", { mcp_grant_missing: false }))
    ).toBeNull();
    expect(getToolRemovalWarningKey(bound("1"))).toBeNull();
  });
});
