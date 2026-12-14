// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { describe, expect, it } from "vitest";
import { isCommunityMcpInstalled } from "@/lib/mcpTools";
import { McpSource, McpTransportType } from "@/const/mcpTools";
import type { CommunityMcpCard, McpServiceItem } from "@/types/mcpTools";

const repositoryService = (
  overrides: Partial<CommunityMcpCard> = {}
): CommunityMcpCard => ({
  name: "shared-name",
  description: "",
  status: "active",
  createdAt: "2026-01-01",
  remotes: [],
  packages: [],
  transportType: McpTransportType.URL,
  serverUrl: "https://example.test/mcp",
  ...overrides,
});

const localService = (
  overrides: Partial<McpServiceItem> = {}
): McpServiceItem => ({
  mcpId: 1,
  name: "shared-name",
  description: "",
  source: McpSource.COMMUNITY,
  enabled: "enabled" as McpServiceItem["enabled"],
  updatedAt: "2026-01-01",
  createTime: "2026-01-01",
  tags: [],
  transportType: McpTransportType.URL,
  serverUrl: "https://example.test/mcp",
  tools: [],
  healthStatus: "unchecked" as McpServiceItem["healthStatus"],
  permission: "EDIT",
  ...overrides,
});

describe("isCommunityMcpInstalled", () => {
  it("does not match same-named publications with different IDs", () => {
    expect(
      isCommunityMcpInstalled(repositoryService({ communityId: 20 }), [
        localService({ communityId: 10 }),
      ])
    ).toBe(false);
  });

  it("matches by publication ID when it is available", () => {
    expect(
      isCommunityMcpInstalled(repositoryService({ communityId: 20 }), [
        localService({ communityId: 20 }),
      ])
    ).toBe(true);
  });

  it("uses name matching only when both records lack a publication ID", () => {
    expect(
      isCommunityMcpInstalled(repositoryService(), [
        localService({ communityId: undefined }),
      ])
    ).toBe(true);
  });
});
