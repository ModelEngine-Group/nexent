// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { describe, expect, it } from "vitest";
import { USER_ROLES } from "@/const/auth";
import { canTakeDownAgentListing } from "@/lib/agentRepositoryTakeDown";
import type { AgentRepositoryListingItem } from "@/types/agentRepository";

type ListingInput = Pick<
  AgentRepositoryListingItem,
  "is_official" | "status" | "is_publisher" | "publisher_tenant_id"
>;

const listing = (overrides: Partial<ListingInput> = {}): ListingInput => ({
  status: "shared" as const,
  is_official: false,
  is_publisher: false,
  publisher_tenant_id: "tenant-a",
  ...overrides,
});

const actor = ({
  role,
  roles,
  tenantId = "tenant-a",
  showAdminMenu = true,
  isDeveloper = true,
}: {
  role?: USER_ROLES;
  roles?: string[];
  tenantId?: string;
  showAdminMenu?: boolean;
  isDeveloper?: boolean;
} = {}) => ({
  user: { role: role ?? USER_ROLES.ADMIN, roles, tenantId },
  showAdminMenu,
  isDeveloper,
});

describe("agent repository take-down visibility", () => {
  it("hides take-down for another tenant administrator", () => {
    expect(
      canTakeDownAgentListing(
        listing({ publisher_tenant_id: "tenant-b" }),
        actor()
      )
    ).toBe(false);
  });

  it("shows take-down for the owning tenant administrator", () => {
    expect(canTakeDownAgentListing(listing(), actor())).toBe(true);
  });

  it("keeps take-down for the owning tenant publisher", () => {
    expect(
      canTakeDownAgentListing(
        listing({ is_publisher: true }),
        actor({ showAdminMenu: false, isDeveloper: true })
      )
    ).toBe(true);
  });

  it("hides take-down for another tenant publisher", () => {
    expect(
      canTakeDownAgentListing(
        listing({ is_publisher: true, publisher_tenant_id: "tenant-b" }),
        actor({ showAdminMenu: false, isDeveloper: true })
      )
    ).toBe(false);
  });

  it("keeps official listings hidden", () => {
    expect(
      canTakeDownAgentListing(listing({ is_official: true }), actor())
    ).toBe(false);
  });

  it("keeps SU behavior unchanged", () => {
    expect(
      canTakeDownAgentListing(
        listing({ publisher_tenant_id: "tenant-b" }),
        actor({ role: USER_ROLES.SU, tenantId: "system" })
      )
    ).toBe(true);
  });
});
