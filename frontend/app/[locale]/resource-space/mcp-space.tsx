// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";

import { isCommunityMcpInstalled } from "@/lib/mcpRepositoryInstallation";
import { useRepositoryPresentation } from "@/hooks/useRepositoryPresentation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { App, Empty, Spin } from "antd";
import { useTranslation } from "react-i18next";
import { parseMcpReviewDeepLinkParams } from "@/lib/notificationNavigation";

import { FILTER_ALL } from "@/const/mcpTools";
import {
  filterByDeploymentType,
  getDeploymentTypeLabelKey,
  matchesNameOrTag,
  resolveDeploymentType,
} from "@/lib/mcpTools";
import { McpDetail } from "@/components/mcp/mcp-detail";
import type { CommunityMcpCard, McpServiceItem } from "@/types/mcpTools";
import type { ResourceRepositoryView } from "@/types/resourceRepository";
import { useMcpServicesList } from "@/hooks/mcpTools/useMcpServicesList";
import { useMcpCommunityBrowser } from "@/hooks/mcpTools/useMcpCommunityBrowser";
import { useMcpCommunityQuickAdd } from "@/hooks/mcpTools/useMcpCommunityQuickAdd";
import { useMyCommunityMcp } from "@/hooks/mcpTools/useMyCommunityMcp";
import { unpublishCommunityMcpTool } from "@/services/mcpToolsService";
import GroupedTagFilter from "@/components/tag/GroupedTagFilter";
import { useTagLibraries, useTagDefinitions } from "@/hooks/useTagManagement";
import { useRepositoryPageSize } from "@/hooks/useRepositoryQueryState";
import ResourceCardGrid from "@/components/resource/ResourceCardGrid";
import McpCommunityRequestError from "./mcp/components/add/community/McpCommunityRequestError";
import McpToolsSearchFilterBar from "./mcp/components/McpToolsSearchFilterBar";
import RepositoryMcpCard from "./mcp/components/RepositoryMcpCard";
import AddMcpServiceModal from "./mcp/components/add/AddMcpServiceModal";
import CommunityQuickAddModal from "./mcp/components/add/community/CommunityQuickAddModal";
import McpServiceDetailModal from "./mcp/components/McpServiceDetailModal";
import RepositoryMcpIcon from "./mcp/components/shared/RepositoryMcpIcon";
import TransportIcon from "./mcp/components/shared/TransportIcon";
import PublishedServiceDetailModal from "./mcp/components/PublishedServiceDetailModal";
import { type DeploymentFilter, PlaceholderBox } from "./my-mcp";

export function McpSpace({
  browser,
  localServices,
  actions,
  onSelect,
  onInstall,
  onOffline,
}: {
  browser: ReturnType<typeof useMcpCommunityBrowser>;
  localServices: McpServiceItem[];
  actions: React.ReactNode;
  onSelect: (service: CommunityMcpCard) => void;
  onInstall: (service: CommunityMcpCard) => void;
  onOffline: (service: CommunityMcpCard) => void;
}) {
  const { t } = useTranslation("common");
  const libraries = useTagLibraries();
  const library = libraries.data?.find(
    (item) => item.bucket_key === "default_resource"
  );
  const definitions = useTagDefinitions(library?.bucket_id ?? null);
  const presentation = useRepositoryPresentation();
  const scrollCards = presentation?.layout === "cards";
  const [pageSize, setPageSize] = useRepositoryPageSize();
  const [deploymentType] = useState<DeploymentFilter>(FILTER_ALL);
  const filteredServices = useMemo(() => {
    if (presentation) return browser.services;
    return filterByDeploymentType(browser.services, deploymentType).filter(
      (item) => matchesNameOrTag(item, browser.filters.search)
    );
  }, [browser.services, browser.filters.search, deploymentType, presentation]);
  const isInstalled = (service: CommunityMcpCard) =>
    isCommunityMcpInstalled(service, localServices);

  return (
    <div
      className={
        scrollCards
          ? "repository-card-scroll flex min-h-0 flex-1 flex-col gap-4"
          : "space-y-4"
      }
    >
      <McpToolsSearchFilterBar
        search={browser.filters.search}
        actions={actions}
        filterAutoWidth
        searchActions={
          <GroupedTagFilter
            className="!h-8 shrink-0"
            label={t("repository.groupedTagFilter.button")}
            title={t("repository.groupedTagFilter.mcpTitle")}
            definitions={definitions.data ?? []}
            loading={libraries.loading || definitions.loading}
            error={libraries.error || definitions.error}
            onRetry={() =>
              void (libraries.error
                ? libraries.refresh()
                : definitions.refresh())
            }
            value={browser.filters.tagPredicates}
            onChange={(value) => browser.updateFilter("tagPredicates", value)}
          />
        }
        onSearchChange={(value) => browser.updateFilter("search", value)}
      />

      <div className={scrollCards ? "flex min-h-0 flex-1 flex-col" : "min-h-0"}>
        {browser.loading ? (
          <PlaceholderBox>
            <Spin />
          </PlaceholderBox>
        ) : browser.error ? (
          <PlaceholderBox>
            <McpCommunityRequestError onRetry={() => void browser.refetch()} />
          </PlaceholderBox>
        ) : filteredServices.length === 0 ? (
          <PlaceholderBox>
            <Empty description={t("mcpTools.repository.empty")} />
          </PlaceholderBox>
        ) : (
          <ResourceCardGrid
            onListSelect={onSelect}
            items={filteredServices}
            page={browser.page}
            total={browser.total}
            onPageChange={browser.setPage}
            pageSize={pageSize}
            onPageSizeChange={presentation ? setPageSize : undefined}
            paginateItems={false}
            showToolbar={false}
            renderItem={(service, index) => (
              <RepositoryMcpCard
                key={`${service.communityId || service.name}-${index}`}
                service={service}
                installed={isInstalled(service)}
                onInstall={onInstall}
                onSelect={onSelect}
                onOffline={onOffline}
              />
            )}
          />
        )}
      </div>
    </div>
  );
}

export function useMcpSpaceController(
  view: ResourceRepositoryView,
  sortByPublished = false
) {
  const { t } = useTranslation("common");
  const presentation = useRepositoryPresentation();
  const { message, modal } = App.useApp();
  const router = useRouter();
  const params = useParams<{ locale: string }>();
  const locale = params.locale || "en";
  const searchParams = useSearchParams();

  const [showAddModal, setShowAddModal] = useState(false);
  const [selectedLocal, setSelectedLocal] = useState<McpServiceItem | null>(
    null
  );
  const [selectedRepository, setSelectedRepository] =
    useState<CommunityMcpCard | null>(null);
  const [selectedPublished, setSelectedPublished] =
    useState<CommunityMcpCard | null>(null);

  const reviewDeepLink = useMemo(
    () => parseMcpReviewDeepLinkParams(searchParams),
    [searchParams]
  );

  const handleReviewDeepLinkConsumed = useCallback(() => {
    // The unified resource repository is the only surface rendering this
    // component; return to its mine view after consuming a review deep link.
    router.replace(`/${locale}/resource-space?tab=mcp&view=mine`);
  }, [locale, router]);

  const localList = useMcpServicesList();
  const consumedLocalTarget = useRef<string | null>(null);
  useEffect(() => {
    const value = searchParams.get("source_mcp_id");
    if (
      searchParams.get("tab") !== "mcp" ||
      !value ||
      value === consumedLocalTarget.current
    )
      return;
    const id = Number(value);
    if (!Number.isSafeInteger(id) || id <= 0) return;
    const service = localList.services.find((item) => item.mcpId === id);
    if (service) {
      consumedLocalTarget.current = value;
      // eslint-disable-next-line react-hooks/set-state-in-effect -- External links open the requested local record.
      setSelectedLocal(service);
    }
  }, [localList.services, searchParams]);

  const myPublished = useMyCommunityMcp(
    view === "mine" || Boolean(reviewDeepLink)
  );
  const [repositoryPageSize] = useRepositoryPageSize();
  const repositoryBrowser = useMcpCommunityBrowser(
    view === "repository",
    repositoryPageSize,
    sortByPublished
  );
  const quickAdd = useMcpCommunityQuickAdd({
    onSuccess: () => setShowAddModal(false),
  });
  const isRepositoryInstalled = useCallback(
    (service: CommunityMcpCard) =>
      isCommunityMcpInstalled(service, localList.services),
    [localList.services]
  );
  const detailMcpIdRef = useRef<number | null>(null);

  const openAddModal = () => {
    setShowAddModal(true);
  };

  const openLocalDetail = (service: McpServiceItem) => {
    detailMcpIdRef.current = service.mcpId;
    setSelectedLocal(service);
  };

  const closeLocalDetail = () => {
    detailMcpIdRef.current = null;
    setSelectedLocal(null);
  };

  const [mineTagRefreshKeys, setMineTagRefreshKeys] = useState<
    Record<number, number>
  >({});

  const handleToggled = async (mcpId: number) => {
    const result = await localList.refetch();
    const updated = result.data?.find((s) => s.mcpId === mcpId);
    if (updated && detailMcpIdRef.current === mcpId) {
      setSelectedLocal(updated);
    }
  };

  const handleTagsChanged = (mcpId: number) => {
    setMineTagRefreshKeys((prev) => ({
      ...prev,
      [mcpId]: (prev[mcpId] ?? 0) + 1,
    }));
  };

  const handleRepositoryOffline = (service: CommunityMcpCard) => {
    if (!service.communityId) return;
    modal.confirm({
      mask: { closable: true },
      title: t("mcpTools.mine.unpublishOnlineVersionTitle"),
      content: t("mcpTools.mine.unpublishOnlineVersionDescription", {
        name: service.name,
      }),
      okText: t("mcpTools.repository.offline"),
      cancelText: t("common.cancel"),
      okButtonProps: { danger: true },
      centered: true,
      onOk: async () => {
        try {
          await unpublishCommunityMcpTool(service.communityId!);
          message.success(t("mcpTools.mine.unpublishOnlineVersionSuccess"));
          await Promise.all([
            repositoryBrowser.refetch(),
            myPublished.refetch(),
            localList.refetch(),
          ]);
        } catch {
          message.error(t("mcpTools.mine.unpublishOnlineVersionFailed"));
        }
      },
    });
  };

  const dialogs = (
    <>
      {selectedLocal ? (
        <McpServiceDetailModal
          selectedService={selectedLocal}
          onClose={closeLocalDetail}
          onToggled={handleToggled}
          onTagsChanged={handleTagsChanged}
        />
      ) : null}

      {selectedRepository ? (
        <McpDetail
          open
          service={selectedRepository}
          installed={isRepositoryInstalled(selectedRepository)}
          icon={
            presentation ? (
              <RepositoryMcpIcon
                deploymentType={resolveDeploymentType(selectedRepository)}
              />
            ) : (
              <TransportIcon
                transportType={selectedRepository.transportType}
                deploymentType={resolveDeploymentType(selectedRepository)}
                label={t(
                  getDeploymentTypeLabelKey(
                    resolveDeploymentType(selectedRepository)
                  )
                )}
                seed={selectedRepository.name}
                className="!size-12 shrink-0 rounded-xl"
              />
            )
          }
          onClose={() => setSelectedRepository(null)}
          onInstall={quickAdd.open}
        />
      ) : null}

      <PublishedServiceDetailModal
        open={Boolean(selectedPublished)}
        service={selectedPublished}
        onClose={() => setSelectedPublished(null)}
      />

      {quickAdd.visible ? (
        <CommunityQuickAddModal controller={quickAdd} />
      ) : null}

      <AddMcpServiceModal
        open={showAddModal}
        onClose={() => setShowAddModal(false)}
      />
    </>
  );

  return {
    repositoryProps: {
      browser: repositoryBrowser,
      localServices: localList.services,
      actions: null,
      onSelect: setSelectedRepository,
      onInstall: quickAdd.open,
      onOffline: handleRepositoryOffline,
    },
    mineProps: {
      localList,
      myPublished,
      actions: null,
      reviewDeepLink,
      onReviewDeepLinkConsumed: handleReviewDeepLinkConsumed,
      onAdd: openAddModal,
      onEditLocal: openLocalDetail,
      onEditCommunity: setSelectedPublished,
      onToggled: handleToggled,
      tagRefreshKeys: mineTagRefreshKeys,
    },
    dialogs,
  };
}
