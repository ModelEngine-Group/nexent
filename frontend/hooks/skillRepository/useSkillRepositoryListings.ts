// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import skillRepositoryService from "@/services/skillRepositoryService";
import type {
  MyEditableSkillListParams,
  SkillRepositoryListingCreatePayload,
  SkillRepositoryListingListParams,
  SkillRepositoryListingStatus,
} from "@/types/skillRepository";

export const SKILL_REPOSITORY_LISTINGS_QUERY_KEY = "skillRepositoryListings";
export const SKILL_REPOSITORY_TAG_STATS_QUERY_KEY = "skillRepositoryTagStats";
export const SKILL_REPOSITORY_DETAIL_QUERY_KEY = "skillRepositoryListingDetail";
export const MY_EDITABLE_SKILLS_QUERY_KEY = "myEditableSkills";
export const MY_EDITABLE_SKILL_COUNTS_QUERY_KEY = "myEditableSkillCounts";
export const SKILLS_LIST_QUERY_KEY = "skills";

export async function invalidateSkillRepositoryCaches(
  queryClient: QueryClient
) {
  const keys = [
    [SKILL_REPOSITORY_LISTINGS_QUERY_KEY],
    [MY_EDITABLE_SKILLS_QUERY_KEY],
    [SKILL_REPOSITORY_DETAIL_QUERY_KEY],
    [MY_EDITABLE_SKILL_COUNTS_QUERY_KEY],
  ] as const;

  await Promise.all(
    keys.map((queryKey) => queryClient.invalidateQueries({ queryKey }))
  );
}

export function useSkillRepositoryListings(
  params?: SkillRepositoryListingListParams,
  enabled = true
) {
  return useQuery({
    queryKey: [SKILL_REPOSITORY_LISTINGS_QUERY_KEY, params],
    queryFn: () => skillRepositoryService.fetchSkillRepositoryListings(params),
    placeholderData: (previous, query) =>
      (query?.queryKey[1] as SkillRepositoryListingListParams | undefined)
        ?.ownership === params?.ownership
        ? previous
        : undefined,
    staleTime: 60_000,
    refetchOnMount: "always",
    enabled,
  });
}

export function useSkillRepositoryTagStats(enabled = true) {
  return useQuery({
    queryKey: [SKILL_REPOSITORY_TAG_STATS_QUERY_KEY],
    queryFn: () => skillRepositoryService.fetchSkillRepositoryTagStats(),
    staleTime: 60_000,
    enabled,
  });
}

export function useMyEditableSkills(
  params?: MyEditableSkillListParams,
  enabled = true
) {
  return useQuery({
    queryKey: [MY_EDITABLE_SKILLS_QUERY_KEY, params],
    queryFn: () => skillRepositoryService.fetchMyEditableSkills(params),
    placeholderData: (previous, query) =>
      (query?.queryKey[1] as MyEditableSkillListParams | undefined)
        ?.ownership === params?.ownership
        ? previous
        : undefined,
    staleTime: 60_000,
    refetchOnMount: "always",
    enabled,
  });
}

export function useMyEditableSkillCounts() {
  return useQuery({
    queryKey: [MY_EDITABLE_SKILL_COUNTS_QUERY_KEY],
    queryFn: () => skillRepositoryService.fetchMyEditableSkillCounts(),
    staleTime: 60_000,
    refetchOnMount: "always",
  });
}

export function useSkillRepositoryListingDetail(
  skillRepositoryId: number | null,
  enabled = true
) {
  return useQuery({
    queryKey: [SKILL_REPOSITORY_DETAIL_QUERY_KEY, skillRepositoryId],
    queryFn: () =>
      skillRepositoryService.fetchSkillRepositoryListingDetail(
        skillRepositoryId as number
      ),
    staleTime: 0,
    enabled: enabled && skillRepositoryId != null,
  });
}

export function useUpdateSkillRepositoryStatus() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({
      skillRepositoryId,
      status,
      content,
    }: {
      skillRepositoryId: number;
      status: SkillRepositoryListingStatus;
      content?: string;
    }) =>
      skillRepositoryService.updateSkillRepositoryStatus(
        skillRepositoryId,
        status,
        content
      ),
    onSuccess: async () => {
      await invalidateSkillRepositoryCaches(queryClient);
    },
  });
}

export function useCreateSkillRepositoryListing() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({
      skillId,
      payload,
    }: {
      skillId: number;
      payload: SkillRepositoryListingCreatePayload;
    }) => skillRepositoryService.createSkillRepositoryListing(skillId, payload),
    onSuccess: async () => {
      await invalidateSkillRepositoryCaches(queryClient);
    },
  });
}

export function useInstallSkillFromRepository() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({
      skillRepositoryId,
      targetName,
    }: {
      skillRepositoryId: number;
      targetName: string;
    }) =>
      skillRepositoryService.installSkillFromRepository(skillRepositoryId, {
        target_name: targetName,
      }),
    onSuccess: async () => {
      await Promise.all([
        invalidateSkillRepositoryCaches(queryClient),
        queryClient.invalidateQueries({ queryKey: [SKILLS_LIST_QUERY_KEY] }),
      ]);
    },
  });
}
