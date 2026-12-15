// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useQuery } from "@tanstack/react-query";
import { useContext } from "react";
import { AuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { fetchCollaboratorCandidates } from "@/services/agentConfigService";

export function useCollaboratorCandidates(enabled: boolean) {
  const user = useContext(AuthorizationContext)?.user;
  return useQuery({
    queryKey: ["agentCollaboratorCandidates", user?.tenantId, user?.id],
    queryFn: ({ signal }) => fetchCollaboratorCandidates(signal),
    enabled,
    refetchOnWindowFocus: false,
  });
}
