// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";
import { usePermission } from "@/hooks/permission/usePermission";
import { REPOSITORY_OWNERSHIP_FILTERS } from "@/const/resourceRepository";

import { useRepositoryTagPredicates } from "@/hooks/useRepositoryTagPredicates";

import {
  useRepositoryPageSize,
  useRepositoryQueryState,
} from "@/hooks/useRepositoryQueryState";
import { useEffect, useMemo, useState } from "react";
import { App, Button, Drawer, Input } from "antd";
import { useTranslation } from "react-i18next";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";

import { useTagDefinitions, useTagLibraries } from "@/hooks/useTagManagement";
import {
  useInstallSkillFromRepository,
  useSkillRepositoryListingDetail,
  useSkillRepositoryListings,
  useUpdateSkillRepositoryStatus,
} from "@/hooks/skillRepository/useSkillRepositoryListings";
import type {
  SkillRepositoryListingItem,
  SkillRepositoryListingStatus,
} from "@/types/skillRepository";
import { SkillDetail } from "./skill/components/skill-detail";
import { RepositoryView } from "./skill/components/RepositoryView";
import { getSkillRepositoryStatusLabel } from "./skill/components/skillRepositoryShared";

const SEARCH_DEBOUNCE_MS = 300;
const STATUS_ACTION_LABEL_KEYS: Partial<
  Record<SkillRepositoryListingStatus, string>
> = {
  not_shared: "skillRepository.action.status.notShared",
  shared: "skillRepository.action.status.shared",
  rejected: "skillRepository.action.status.rejected",
};

export function SkillSpace({
  active,
  enhanced = false,
  sortByPublished = false,
}: {
  active: boolean;
  enhanced?: boolean;
  sortByPublished?: boolean;
}) {
  const { t } = useTranslation("common");
  const { message, modal } = App.useApp();
  const { user } = useAuthorizationContext();
  const { can } = usePermission();
  const isAdmin = can("skill_market:full_scope");
  const [pageSize, setPageSize] = useRepositoryPageSize();
  const [repositoryPage, setRepositoryPage] = useRepositoryQueryState(
    "page",
    1
  );
  const [repositorySearch, setRepositorySearch] = useRepositoryQueryState(
    "search",
    ""
  );
  const [repositoryTagPredicates, setRepositoryTagPredicates] =
    useRepositoryTagPredicates();
  const [ownership] = useRepositoryQueryState(
    "ownership", "all", REPOSITORY_OWNERSHIP_FILTERS
  );
  const [debouncedRepositorySearch, setDebouncedRepositorySearch] =
    useState("");
  const [detailRepositoryId, setDetailRepositoryId] = useState<number | null>(
    null
  );
  const [copyListing, setCopyListing] =
    useState<SkillRepositoryListingItem | null>(null);
  const [copyTargetName, setCopyTargetName] = useState("");
  const [copyNameError, setCopyNameError] = useState<string | null>(null);
  const { data: tagLibraries } = useTagLibraries();
  const defaultTagLibrary =
    tagLibraries?.find(
      (library) => library.bucket_key === "default_resource"
    ) ?? null;
  const { data: tagDefinitions } = useTagDefinitions(
    defaultTagLibrary?.bucket_id ?? null
  );

  useEffect(() => {
    const timer = window.setTimeout(
      () => setDebouncedRepositorySearch(repositorySearch),
      SEARCH_DEBOUNCE_MS
    );
    return () => window.clearTimeout(timer);
  }, [repositorySearch]);

  const repositoryParams = useMemo(
    () => ({
      status: "shared" as const,
      ...(ownership !== "all" ? { ownership } : {}),
      ...(enhanced ? { include_installations: true } : {}),
      ...(sortByPublished ? { sort_by_published_time: true } : {}),
      page: repositoryPage,
      page_size: pageSize,
      ...(debouncedRepositorySearch.trim()
        ? { search: debouncedRepositorySearch.trim() }
        : {}),
      ...(repositoryTagPredicates.length > 0
        ? { tag_predicates: repositoryTagPredicates }
        : {}),
    }),
    [
      enhanced,
      sortByPublished,
      debouncedRepositorySearch,
      repositoryPage,
      pageSize,
      repositoryTagPredicates,
      ownership,
    ]
  );
  const {
    data: repositoryData,
    isLoading: isRepositoryLoading,
    isError: isRepositoryError,
    isFetching: isRepositoryFetching,
    refetch: refetchRepository,
  } = useSkillRepositoryListings(repositoryParams, active);
  const installMutation = useInstallSkillFromRepository();
  const updateStatusMutation = useUpdateSkillRepositoryStatus();
  const {
    data: detailData,
    isLoading: isDetailLoading,
    isError: isDetailError,
    isFetching: isDetailFetching,
    refetch: refetchDetail,
  } = useSkillRepositoryListingDetail(
    detailRepositoryId,
    detailRepositoryId != null
  );
  const repositoryItems = repositoryData?.items ?? [];
  const selectedListing = repositoryItems.find(
    (listing) => listing.skill_repository_id === detailRepositoryId
  );
  const repositoryTotal = repositoryData?.pagination?.total ?? 0;
  const updatingRepositoryId = updateStatusMutation.isPending
    ? (updateStatusMutation.variables?.skillRepositoryId ?? null)
    : null;
  const installingRepositoryId = installMutation.isPending
    ? (installMutation.variables?.skillRepositoryId ?? null)
    : null;

  useEffect(() => {
    if (active) refetchRepository().catch(() => {});
  }, [active, refetchRepository]);

  useEffect(() => {
    const total = repositoryData?.pagination?.total;
    if (total == null) return;
    const totalPages = Math.max(1, Math.ceil(total / pageSize));
    if (repositoryPage > totalPages) {
      /* eslint-disable react-hooks/set-state-in-effect -- Clamp after server pagination changes. */
      setRepositoryPage(totalPages);
      /* eslint-enable react-hooks/set-state-in-effect */
    }
  }, [repositoryData?.pagination?.total, repositoryPage, pageSize]);
  const getDuplicateSkillNames = (error: unknown): string[] | null => {
    const detail =
      error instanceof Error && "detail" in error
        ? (error as { detail?: unknown }).detail
        : null;
    if (
      typeof detail !== "object" ||
      detail == null ||
      !("type" in detail) ||
      (detail as { type?: unknown }).type !== "skill_duplicate"
    ) {
      return null;
    }
    const duplicates = (detail as { duplicate_skills?: unknown })
      .duplicate_skills;
    return Array.isArray(duplicates)
      ? duplicates.filter((name): name is string => typeof name === "string")
      : [];
  };

  const openDetail = (listing: SkillRepositoryListingItem) => {
    setDetailRepositoryId(listing.skill_repository_id);
  };

  const handleInstall = (listing: SkillRepositoryListingItem) => {
    const baseName = listing.name?.trim() || "Skill";
    setCopyListing(listing);
    setCopyTargetName(
      t("skillRepository.copy.defaultName", { name: baseName })
    );
    setCopyNameError(null);
  };

  const handleConfirmInstall = async () => {
    if (!copyListing) {
      return;
    }
    const targetName = copyTargetName.trim();
    if (!targetName) {
      setCopyNameError(t("skillRepository.copy.nameRequired"));
      return;
    }
    try {
      setCopyNameError(null);
      const result = await installMutation.mutateAsync({
        skillRepositoryId: copyListing.skill_repository_id,
        targetName,
      });
      message.success(
        result.name
          ? t("skillRepository.copy.successWithName", { name: result.name })
          : t("skillRepository.copy.success")
      );
      setCopyListing(null);
      setCopyTargetName("");
    } catch (error) {
      const duplicateNames = getDuplicateSkillNames(error);
      if (duplicateNames) {
        setCopyNameError(
          duplicateNames.length > 0
            ? t("skillRepository.copy.duplicateWithNames", {
                names: duplicateNames.join("、"),
              })
            : t("skillRepository.copy.duplicate")
        );
        return;
      }
      message.error(
        error instanceof Error
          ? error.message
          : t("skillRepository.copy.failed")
      );
    }
  };

  const handleUpdateStatus = async (
    listing: SkillRepositoryListingItem,
    status: SkillRepositoryListingStatus,
    content?: string
  ) => {
    try {
      await updateStatusMutation.mutateAsync({
        skillRepositoryId: listing.skill_repository_id,
        status,
        content,
      });
      message.success(
        t("skillRepository.action.success", {
          action: STATUS_ACTION_LABEL_KEYS[status]
            ? t(STATUS_ACTION_LABEL_KEYS[status])
            : getSkillRepositoryStatusLabel(t, status),
        })
      );
    } catch (error) {
      message.error(
        error instanceof Error
          ? error.message
          : t("skillRepository.common.statusUpdateFailed")
      );
    }
  };
  const confirmTakeDown = (listing: SkillRepositoryListingItem) => {
    if (!(listing.can_take_down ?? isAdmin) || listing.status !== "shared") {
      return;
    }
    modal.confirm({
      mask: { closable: true },
      title: t("skillRepository.action.confirmTakeDown"),
      content: listing.name,
      okText: t("skillRepository.action.status.notShared"),
      cancelText: t("common.cancel"),
      okButtonProps: { danger: true },
      onOk: () => handleUpdateStatus(listing, "not_shared"),
    });
  };
  return (
    <>
      {active ? (
        <RepositoryView
          searchQuery={repositorySearch}
          onSearchChange={(value) => {
            setRepositorySearch(value);
            setRepositoryPage(1);
          }}
          tagDefinitions={tagDefinitions ?? []}
          tagPredicates={repositoryTagPredicates}
          onTagPredicatesChange={(value) => {
            setRepositoryTagPredicates(value);
            setRepositoryPage(1);
          }}
          listings={repositoryItems}
          isLoading={isRepositoryLoading}
          isError={isRepositoryError}
          isFetching={isRepositoryFetching}
          page={repositoryPage}
          total={repositoryTotal}
          onPageChange={setRepositoryPage}
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          onRetry={() => refetchRepository()}
          enhanced={enhanced}
          onInstall={handleInstall}
          onDetailClick={openDetail}
          showAdminMenu={isAdmin}
          onTakeDown={confirmTakeDown}
          installingRepositoryId={installingRepositoryId}
          takingDownRepositoryId={updatingRepositoryId}
        />
      ) : null}
      <SkillDetail
        open={detailRepositoryId != null}
        detail={detailData}
        isLoading={isDetailLoading}
        isError={isDetailError}
        isFetching={isDetailFetching}
        onClose={() => setDetailRepositoryId(null)}
        onRetry={() => refetchDetail()}
        onInstall={() => {
          if (selectedListing) handleInstall(selectedListing);
        }}
        installDisabled={
          !selectedListing ||
          (enhanced && selectedListing.installation_state !== "not_installed")
        }
        installing={installingRepositoryId === detailRepositoryId}
        installed={
          enhanced && selectedListing?.installation_state === "installed"
        }
      />
      <Drawer
        size="min(800px, 100vw)"
        destroyOnHidden
        title={t("skillRepository.copy.title")}
        open={copyListing != null}
        footer={
          <div className="flex justify-end gap-2">
            <Button
              disabled={installMutation.isPending}
              onClick={() => {
                setCopyListing(null);
                setCopyTargetName("");
                setCopyNameError(null);
              }}
            >
              {t("common.cancel")}
            </Button>
            <Button
              type="primary"
              loading={installMutation.isPending}
              onClick={handleConfirmInstall}
            >
              {t("skillRepository.copy.confirm")}
            </Button>
          </div>
        }
        onClose={() => {
          setCopyListing(null);
          setCopyTargetName("");
          setCopyNameError(null);
        }}
      >
        <div className="space-y-2 pt-2">
          <label className="text-sm font-medium text-slate-700 dark:text-slate-200">
            {t("skillRepository.copy.nameLabel")}
          </label>
          <Input
            value={copyTargetName}
            status={copyNameError ? "error" : undefined}
            placeholder={t("skillRepository.copy.namePlaceholder")}
            maxLength={100}
            onChange={(event) => {
              setCopyTargetName(event.target.value);
              if (copyNameError) {
                setCopyNameError(null);
              }
            }}
            onPressEnter={handleConfirmInstall}
          />
          {copyNameError ? (
            <p className="text-sm text-red-500">{copyNameError}</p>
          ) : (
            <p className="text-sm text-slate-500">
              {t("skillRepository.copy.renameHint")}
            </p>
          )}
        </div>
      </Drawer>
    </>
  );
}
