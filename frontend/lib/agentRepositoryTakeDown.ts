// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { isSuperAdmin } from "@/lib/roles";
import type { AgentRepositoryListingItem } from "@/types/agentRepository";
import type { User } from "@/types/auth";

type AgentTakeDownActor =
  | Pick<User, "role" | "roles" | "tenantId">
  | null
  | undefined;

export function canTakeDownAgentListing(
  listing: Pick<
    AgentRepositoryListingItem,
    "is_official" | "status" | "is_publisher" | "publisher_tenant_id"
  >,
  actor: {
    user: AgentTakeDownActor;
    showAdminMenu: boolean;
    isDeveloper: boolean;
  }
): boolean {
  if (listing.is_official) return false;
  const ownsTenant =
    isSuperAdmin(actor.user) ||
    (!!actor.user?.tenantId &&
      actor.user.tenantId === listing.publisher_tenant_id);
  if (!ownsTenant) return false;
  return (
    actor.showAdminMenu ||
    (actor.isDeveloper &&
      listing.status === "shared" &&
      listing.is_publisher === true)
  );
}
