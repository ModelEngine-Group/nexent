// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { describe, expect, it } from "vitest";
import { canTakeDownAgentListing } from "@/lib/agentRepositoryTakeDown";
import { pickApplyListingPrefillSource } from "@/lib/agentRepositoryMine";
import type { AgentRepositoryListingItem } from "@/types/agentRepository";

describe("UT-FE-021 Agent repository version actions", () => {
  const actor = { user: { tenantId: "a", role: "DEV" as const }, showAdminMenu: false, isDeveloper: true };
  const shared = {
    status: "shared", version_label: "v2", is_official: false, is_publisher: true, publisher_tenant_id: "a",
  } as AgentRepositoryListingItem;
  const pending = { ...shared, status: "pending_review" as const, version_label: "v3" };

  it("permits a developer to take down only their own shared tenant listing", () => {
    expect(canTakeDownAgentListing(shared, actor)).toBe(true);
    expect(canTakeDownAgentListing(pending, actor)).toBe(false);
    expect(canTakeDownAgentListing({ ...shared, is_publisher: false }, actor)).toBe(false);
    expect(canTakeDownAgentListing({ ...shared, publisher_tenant_id: "b" }, actor)).toBe(false);
  });

  it("prefers the current version, otherwise uses a shared version only", () => {
    expect(pickApplyListingPrefillSource([pending, shared], "v3")).toBe(pending);
    expect(pickApplyListingPrefillSource([pending, shared], "v4")).toBe(shared);
    expect(pickApplyListingPrefillSource([pending])).toBeNull();
  });
});
