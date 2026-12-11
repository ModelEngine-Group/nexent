// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { useMemo } from "react";

import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { useGroupList } from "@/hooks/group/useGroupList";
import { usePermission } from "@/hooks/permission/usePermission";

export interface AidpGroupOption {
  value: number;
  label: string;
}

/**
 * Group names for the scope summary that the AIDP list and detail pages show.
 *
 * Grants themselves are read and edited through the common grant field, which
 * loads the group tree on its own.
 */
export const useAidpGroupOptions = () => {
  const { user } = useAuthorizationContext();
  const { can, isReady } = usePermission();
  const canReadGroups = can("group:read");
  const tenantId = user?.tenantId ?? null;
  const groupQuery = useGroupList(canReadGroups ? tenantId : null);
  const groupListData = groupQuery.data;
  const groupOptions = useMemo<AidpGroupOption[]>(
    () =>
      (groupListData?.groups ?? []).map((group) => ({
        value: group.group_id,
        label: group.group_name,
      })),
    [groupListData]
  );

  return {
    canReadGroups,
    groupOptions,
    groupsLoading: !isReady || groupQuery.isFetching,
    groupsError: groupQuery.error,
  };
};
