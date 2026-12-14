// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useQuery } from "@tanstack/react-query";

import { casService } from "@/services/casService";

/**
 * Whether this deployment has CAS sign-in enabled.
 *
 * Only then can a user have a CAS name, so tables that show a "Name" column
 * next to the email do so only when this is true. Without CAS every cell of
 * that column would be a placeholder. The answer is read from the public CAS
 * configuration endpoint, not from the signed-in user: a local administrator
 * of a CAS deployment still manages CAS users.
 *
 * Returns false until the configuration is known and also when it cannot be
 * read, which hides the column rather than showing an empty one.
 */
export function useCasEnabled(): boolean {
  const { data } = useQuery({
    queryKey: ["cas-config"],
    queryFn: () => casService.getConfig(),
    // The service already caches a successful answer for five minutes.
    staleTime: 1000 * 60 * 5,
    retry: false,
  });

  return data?.enabled === true;
}
