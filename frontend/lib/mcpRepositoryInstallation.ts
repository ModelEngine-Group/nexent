// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { CommunityMcpCard, McpServiceItem } from "@/types/mcpTools";

/** Resolve installed state consistently for repository cards and details. */
export function isCommunityMcpInstalled(
  service: Pick<CommunityMcpCard, "communityId" | "marketId" | "name">,
  localServices: readonly Pick<
    McpServiceItem,
    "communityId" | "marketId" | "name" | "permission"
  >[],
): boolean {
  const publicationId = service.communityId ?? service.marketId;
  return localServices.some((local) => {
    if (local.permission !== "EDIT") return false;
    const localPublicationId = local.communityId ?? local.marketId;
    if (publicationId != null) {
      return localPublicationId === publicationId;
    }
    // Name matching is only safe when both records are legacy records without
    // a publication identity.
    return localPublicationId == null && local.name === service.name;
  });
}
