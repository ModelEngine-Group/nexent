// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useRepositoryTagPredicates } from "@/hooks/useRepositoryTagPredicates";
import SkillExportButton from "@/components/skill/SkillExportButton";
import { resourceItemsPerPage } from "@/const/resource";
import { REPOSITORY_OWNERSHIP_FILTERS } from "@/const/resourceRepository";

import {
  useRepositoryPageSize,
  useRepositoryQueryState,
} from "@/hooks/useRepositoryQueryState";
import { useCallback, useEffect, useMemo, useState } from "react";
import { App } from "antd";
import dynamic from "next/dynamic";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useTagDefinitions, useTagLibraries } from "@/hooks/useTagManagement";
import type { TagResourcePredicate } from "@/types/tagManagement";
import {
  invalidateSkillRepositoryCaches,
  SKILLS_LIST_QUERY_KEY,
  useCreateSkillRepositoryListing,
  useMyEditableSkills,
  useUpdateSkillRepositoryStatus,
} from "@/hooks/skillRepository/useSkillRepositoryListings";
import { parseSkillReviewDeepLinkParams } from "@/lib/notificationNavigation";
import { ApiError } from "@/services/api";
import { deleteSkillByName } from "@/services/skillService";
import { useRepositoryPresentation } from "@/hooks/useRepositoryPresentation";
import { deleteLocalRepositorySkill, fetchLocalSkillArchive } from "@/services/skillRepositoryService";
import { fetchMyEditableSkills } from "@/services/skillRepositoryService";
import type {
  MyEditableSkillItem,
  MySkillRepositoryInfoItem,
} from "@/types/skillRepository";
import type { Skill } from "@/types/agentConfig";
import {
  isNewSkillPaddingItem,
  MineSkillsView,
} from "./skill/components/MineSkillsView";

const SkillBuildModal = dynamic(
  () => import("@/components/skill/SkillBuildModal"),
  { ssr: false }
);
const SkillCreateModal = dynamic(
  () => import("@/components/skill/SkillCreateModal"),
  { ssr: false }
);
const SkillChatCreateModal = dynamic(
  () => import("@/components/skill/SkillChatCreateModal"),
  { ssr: false }
);
const SkillDetailModal = dynamic(
  () => import("@/components/skill/SkillDetailModal"),
  { ssr: false }
);
const SEARCH_DEBOUNCE_MS = 300;

export function MySkill({ active }: { active: boolean }) {
  const { t } = useTranslation("common");
  const presentation = useRepositoryPresentation();
  const { message } = App.useApp();
  const renderExport = (skill: MyEditableSkillItem | null) =>
    skill ? (
      <SkillExportButton
        key={skill.skill_id}
        name={skill.name ?? ""}
        loadArchive={() => fetchLocalSkillArchive(skill.skill_id)}
      />
    ) : undefined;
  const [pageSize, setPageSize] = useRepositoryPageSize();
  const queryClient = useQueryClient();
  const searchParams = useSearchParams();
  const router = useRouter();
  const params = useParams<{ locale: string }>();
  const locale = params.locale || "en";
  const [minePage, setMinePage] = useRepositoryQueryState("page", 1);
  const [mineSearch, setMineSearch] = useRepositoryQueryState("search", "");
  const [mineTagPredicates, setMineTagPredicates] =
    useRepositoryTagPredicates();
  const [debouncedMineSearch, setDebouncedMineSearch] = useState("");
  const [skillBuildOpen, setSkillBuildOpen] = useState(false);
  const [skillChatOpen, setSkillChatOpen] = useState(false);
  const [skillBuildLoaded, setSkillBuildLoaded] = useState(false);
  const [editingSkill, setEditingSkill] = useState<MyEditableSkillItem | null>(
    null
  );
  useEffect(() => {
    if (!active) return;
    const id = Number(
      searchParams.get("edit_skill_id") ??
        (searchParams.get("tab") === "skill"
          ? searchParams.get("skill_id")
          : null)
    );
    if (!Number.isSafeInteger(id) || id <= 0) return;
    let cancelled = false;
    void (async () => {
      try {
        for (let page = 1; ; page += 1) {
          const result = await fetchMyEditableSkills({
            ownership: "all",
            page,
            page_size: 100,
            new_skill_padding: false,
          });
          if (cancelled) return;
          const skill = result.items.find(
            (item): item is MyEditableSkillItem =>
              "skill_id" in item && item.skill_id === id
          );
          if (skill) {
            setEditingSkill(skill);
            setSkillBuildLoaded(true);
            setSkillBuildOpen(true);
            return;
          }
          if (page >= result.pagination.total_pages) {
            message.warning(t("ui.localization.skillEditDenied"));
            return;
          }
        }
      } catch {
        if (!cancelled) message.error(t("ui.localization.skillLoadFailed"));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [active, searchParams, message, t]);
  const [skillDetailLoaded, setSkillDetailLoaded] = useState(false);
  const [viewingSkill, setViewingSkill] = useState<MyEditableSkillItem | null>(
    null
  );
  const { data: tagLibraries } = useTagLibraries();
  const defaultTagLibrary =
    tagLibraries?.find(
      (library) => library.bucket_key === "default_resource"
    ) ?? null;
  const { data: mineTagDefinitions } = useTagDefinitions(
    defaultTagLibrary?.bucket_id ?? null
  );

  useEffect(() => {
    const timer = window.setTimeout(
      () => setDebouncedMineSearch(mineSearch),
      SEARCH_DEBOUNCE_MS
    );
    return () => window.clearTimeout(timer);
  }, [mineSearch]);

  const reviewDeepLink = useMemo(
    () => parseSkillReviewDeepLinkParams(searchParams),
    [searchParams]
  );
  const handleReviewDeepLinkConsumed = useCallback(() => {
    // The unified resource repository is the only surface rendering this
    // component; return to its mine view after consuming a review deep link.
    router.replace(`/${locale}/resource-space?tab=skill&view=mine`);
  }, [locale, router]);
  const [ownership] = useRepositoryQueryState(
    "ownership", "all", REPOSITORY_OWNERSHIP_FILTERS
  );
  const [batchMode, setBatchMode] = useState(false);
  const itemsPerPage = resourceItemsPerPage(
    pageSize,
    presentation?.layout === "cards" && !batchMode
  );
  const mineParams = useMemo(
    () => ({
      page: minePage,
      page_size: itemsPerPage,
      ...(ownership !== "all" ? { ownership } : {}),
      ...(debouncedMineSearch.trim()
        ? { search: debouncedMineSearch.trim() }
        : {}),
      ...(mineTagPredicates.length > 0
        ? { tag_predicates: mineTagPredicates }
        : {}),
      ...(!presentation &&
      !debouncedMineSearch.trim() &&
      mineTagPredicates.length === 0
        ? { new_skill_padding: true }
        : {}),
    }),
    [
      debouncedMineSearch,
      minePage,
      mineTagPredicates,
      ownership,
      itemsPerPage,
      presentation,
    ]
  );
  const {
    data: mineData,
    isLoading: isMineLoading,
    isError: isMineError,
    isFetching: isMineFetching,
    refetch: refetchMine,
  } = useMyEditableSkills(mineParams, active);
  const { data: deepLinkMineData, isLoading: isDeepLinkMineLoading } =
    useMyEditableSkills(
      { ownership: "all", page: 1, page_size: 100, new_skill_padding: false },
      active && reviewDeepLink != null
    );
  const createListingMutation = useCreateSkillRepositoryListing();
  const updateStatusMutation = useUpdateSkillRepositoryStatus();
  const mineItems = mineData?.items ?? [];
  const mineTotal = mineData?.pagination?.total ?? 0;
  const deepLinkFallbackSkill = useMemo(() => {
    if (!reviewDeepLink) return null;
    const items = deepLinkMineData?.items ?? [];
    return (
      items.find(
        (item): item is MyEditableSkillItem =>
          !isNewSkillPaddingItem(item) &&
          item.skill_id === reviewDeepLink.skillId
      ) ?? null
    );
  }, [deepLinkMineData?.items, reviewDeepLink]);

  useEffect(() => {
    if (active) refetchMine().catch(() => {});
  }, [active, refetchMine]);

  useEffect(() => {
    const total = mineData?.pagination?.total;
    if (total == null) return;
    const totalPages = Math.max(1, Math.ceil(total / itemsPerPage));
    if (minePage > totalPages) {
      /* eslint-disable react-hooks/set-state-in-effect -- Clamp after server pagination changes. */
      setMinePage(totalPages);
      /* eslint-enable react-hooks/set-state-in-effect */
    }
  }, [mineData?.pagination?.total, minePage, itemsPerPage]);
  const handleSetNotShared = async (
    repositoryInfo: MySkillRepositoryInfoItem
  ) => {
    const wasShared = repositoryInfo.status === "shared";
    await updateStatusMutation.mutateAsync({
      skillRepositoryId: repositoryInfo.skill_repository_id,
      status: "not_shared",
    });
    message.success(
      wasShared
        ? t("repository.mine.takeDownSuccess")
        : t("repository.mine.cancelApplySuccess")
    );
  };

  const refreshSkillCaches = async () => {
    await Promise.all([
      invalidateSkillRepositoryCaches(queryClient),
      queryClient.invalidateQueries({ queryKey: [SKILLS_LIST_QUERY_KEY] }),
    ]);
  };

  const handleSkillBuildSuccess = async () => {
    await refreshSkillCaches().catch(() => {});
  };

  const handleSkillEditSuccess = async () => {
    if (
      editingSkill?.can_publish === true &&
      editingSkill.latest_review?.status !== "pending_review" &&
      editingSkill.repository_info?.some((listing) => listing.status === "shared")
    ) {
      message.info(t("skillRepository.mine.savedVersionUpdateHint"), 6);
    }
    await handleSkillBuildSuccess();
  };
  return (
    <>
      {active ? (
        <MineSkillsView
          batchMode={batchMode}
          setBatchMode={setBatchMode}
          skills={mineItems}
          searchQuery={mineSearch}
          onSearchChange={(value) => {
            setMineSearch(value);
            setMinePage(1);
          }}
          tagDefinitions={mineTagDefinitions ?? []}
          tagPredicates={mineTagPredicates}
          onTagPredicatesChange={(value) => {
            setMineTagPredicates(value);
            setMinePage(1);
          }}
          isLoading={isMineLoading}
          isError={isMineError}
          isFetching={isMineFetching}
          page={minePage}
          total={mineTotal}
          onPageChange={setMinePage}
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          onRetry={() => refetchMine()}
          onCreateSkill={() => {
            setEditingSkill(null);
            setSkillBuildLoaded(true);
            setSkillBuildOpen(true);
          }}
          onCreateSkillWithChat={() => setSkillChatOpen(true)}
          onEditSkill={(skill) => {
            setEditingSkill(skill);
            setSkillBuildLoaded(true);
            setSkillBuildOpen(true);
          }}
          onViewSkill={(skill) => {
            setSkillDetailLoaded(true);
            setViewingSkill(skill);
          }}
          onDeleteSkill={async (skill) => {
            const name = skill.name?.trim();
            if (!name) {
              message.error(t("skillRepository.delete.emptyName"));
              return;
            }
            const result = presentation
              ? (await deleteLocalRepositorySkill(skill.skill_id),
                { success: true, message: "" })
              : await deleteSkillByName(name);
            if (!result.success) {
              message.error(
                result.message || t("repository.mine.deleteFailed")
              );
              throw new Error(result.message || "Delete skill failed");
            }
            message.success(t("repository.mine.deleteSuccess"));
            await refreshSkillCaches();
          }}
          onApplyListing={async (skill, payload) => {
            try {
              await createListingMutation.mutateAsync({
                skillId: skill.skill_id,
                payload,
              });
              message.success(t("repository.mine.applySuccess"));
            } catch (error) {
              if (error instanceof ApiError && Number(error.code) === 403) {
                message.error(t("skillRepository.mine.applyForbidden"));
                throw error;
              }
              message.error(
                error instanceof Error
                  ? error.message
                  : t("repository.mine.applyError")
              );
              throw error;
            }
          }}
          isUpdatingStatus={updateStatusMutation.isPending}
          onSetNotShared={handleSetNotShared}
          reviewDeepLink={reviewDeepLink}
          deepLinkFallbackSkill={deepLinkFallbackSkill}
          deepLinkFallbackLoading={isDeepLinkMineLoading}
          onReviewDeepLinkConsumed={handleReviewDeepLinkConsumed}
        />
      ) : null}
      {skillChatOpen && (
        <SkillChatCreateModal
          open
          onClose={() => setSkillChatOpen(false)}
          onSuccess={handleSkillBuildSuccess}
        />
      )}
      {skillBuildLoaded && presentation && !editingSkill ? (
        <SkillCreateModal
          initialMode="import"
          importOnly
          open={skillBuildOpen}
          onClose={() => setSkillBuildOpen(false)}
          onSuccess={handleSkillBuildSuccess}
        />
      ) : skillBuildLoaded ? (
        <SkillBuildModal
          exportAction={renderExport(editingSkill)}
          repositoryLayout={Boolean(presentation)}
          isOpen={skillBuildOpen}
          editingSkill={editingSkill}
          onCancel={() => {
            setSkillBuildOpen(false);
            setEditingSkill(null);
          }}
          onSuccess={handleSkillEditSuccess}
        />
      ) : null}
      {skillDetailLoaded ? (
        <SkillDetailModal
          exportAction={renderExport(viewingSkill)}
          repositoryLayout={Boolean(presentation)}
          open={viewingSkill != null}
          skill={
            viewingSkill
              ? ({
                  skill_id: viewingSkill.skill_id,
                  name: viewingSkill.name || "",
                  description: viewingSkill.description || "",
                  source: viewingSkill.source || "custom",
                  tags: viewingSkill.tags || [],
                } satisfies Skill)
              : null
          }
          onClose={() => setViewingSkill(null)}
        />
      ) : null}
    </>
  );
}
