// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchGroupTree, type Group } from "@/services/groupService";
import { buildGroupTree, type GroupTreeNode } from "@/hooks/group/groupDisplay";

const EMPTY_GROUPS: Group[] = [];

/**
 * Shared tenant group tree source (POST /groups/tree).
 * Returns the flat rows, the assembled tree (siblings by group_id asc) and a
 * byId map; any logged-in role may read it, SU may pass another tenant.
 */
export function useGroupTree(
  tenantId: string | null,
  options?: { enabled?: boolean }
) {
  const query = useQuery({
    queryKey: ["group-tree", tenantId],
    queryFn: () => fetchGroupTree(tenantId!),
    enabled: tenantId !== null && (options?.enabled ?? true),
    staleTime: 1000 * 30,
    refetchOnMount: "always",
  });

  const flat = query.data ?? EMPTY_GROUPS;
  const tree = useMemo<GroupTreeNode[]>(() => buildGroupTree(flat), [flat]);
  const byId = useMemo(
    () => new Map<number, Group>(flat.map((g) => [g.group_id, g])),
    [flat]
  );

  return { ...query, flat, tree, byId };
}
