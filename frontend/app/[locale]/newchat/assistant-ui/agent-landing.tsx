// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import type { FC } from "react";
import { useState, useEffect, useMemo, useCallback } from "react";
import {
  ConfigProvider,
  Dropdown,
  Tabs,
  type MenuProps,
  Input,
  Pagination,
} from "antd";

import antdZhCn from "antd/locale/zh_CN";
import antdEnUs from "antd/locale/en_US";
import {
  SparklesIcon,
  SearchIcon,
  MoreHorizontal,
  Star,
  MessageSquarePlus,
} from "lucide-react";
import { useAgentDiscovery } from "@/hooks/agent/useAgentDiscovery";
import { useRouter } from "next/navigation";
import type { AgentDiscoveryTab, PublishedAgent } from "@/types/agentConfig";
import { getAgentIcon } from "@/lib/chat/agentIconUtils";
import { useTranslation } from "react-i18next";
import {
  readSessionRecentAgentIds,
  RECENT_AGENT_IDS_KEY,
} from "./recent-agent-ids";

const LAST_USED_AGENT_KEY = "nexent_last_used_agent_id";
const FAVORITE_AGENT_IDS_KEY = "nexent_favorite_agent_ids";

function setLastUsedAgentId(agentId: number): void {
  if (typeof window === "undefined") return;
  sessionStorage.setItem(LAST_USED_AGENT_KEY, agentId.toString());
}

function readIdList(storage: Storage | null, key: string): number[] {
  if (!storage) return [];
  try {
    const parsed = JSON.parse(storage.getItem(key) || "[]");
    return Array.isArray(parsed)
      ? parsed.filter((value): value is number => typeof value === "number")
      : [];
  } catch {
    return [];
  }
}

export interface AgentLandingPageProps {
  onSelectAgent: (agent: PublishedAgent) => void;
}

export const AgentLandingPage: FC<AgentLandingPageProps> = ({
  onSelectAgent,
}) => {
  const { t, i18n } = useTranslation();
  const antdLocale = i18n.language?.startsWith("zh") ? antdZhCn : antdEnUs;
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(12);
  const [activeTab, setActiveTab] = useState<AgentDiscoveryTab>("all");
  const [favoriteIds, setFavoriteIds] = useState<number[]>([]);
  const [recentIds, setRecentIds] = useState<number[]>([]);

  const [search, setSearch] = useState("");
  const [querySearch, setQuerySearch] = useState("");
  const normalizedSearch = search.trim();
  useEffect(() => {
    if (normalizedSearch === querySearch) return;
    const timeout = window.setTimeout(
      () => setQuerySearch(normalizedSearch),
      250
    );
    return () => window.clearTimeout(timeout);
  }, [normalizedSearch, querySearch]);
  useEffect(() => {
    setFavoriteIds(readIdList(window.localStorage, FAVORITE_AGENT_IDS_KEY));
    setRecentIds(readSessionRecentAgentIds());
  }, []);
  const favoriteIdSet = useMemo(() => new Set(favoriteIds), [favoriteIds]);
  const { data, isLoading, isError, refetch } = useAgentDiscovery(
    {
      tab: activeTab,
      page,
      pageSize,
      search: querySearch,
      agentIds:
        activeTab === "favorites"
          ? favoriteIds
          : activeTab === "recent"
            ? recentIds
            : undefined,
    },
    normalizedSearch === querySearch
  );
  const pageAgents = data?.items ?? [];
  const totalCount = data?.total ?? 0;

  useEffect(() => {
    if (data && page > Math.max(1, Math.ceil(data.total / pageSize))) {
      setPage(Math.max(1, Math.ceil(data.total / pageSize)));
    }
  }, [data, page, pageSize]);

  const toggleFavorite = useCallback((agentId: number) => {
    setFavoriteIds((prev) => {
      const next = prev.includes(agentId)
        ? prev.filter((id) => id !== agentId)
        : [agentId, ...prev];
      try {
        window.localStorage.setItem(
          FAVORITE_AGENT_IDS_KEY,
          JSON.stringify(next)
        );
      } catch {
        // storage unavailable (private mode): keep in-memory only
      }
      return next;
    });
  }, []);

  const handleSelectAgent = (agent: PublishedAgent) => {
    const agentKey = agent.agent_id;
    setLastUsedAgentId(agentKey);
    setRecentIds((prev) => {
      const next = [agentKey, ...prev.filter((id) => id !== agentKey)].slice(
        0,
        50
      );
      try {
        window.sessionStorage.setItem(
          RECENT_AGENT_IDS_KEY,
          JSON.stringify(next)
        );
      } catch {
        // storage unavailable: keep in-memory only
      }
      return next;
    });
    onSelectAgent(agent);
  };

  const handleSearchChange = (value: string) => {
    setSearch(value);
    setPage(1);
  };

  const handleTabChange = (key: string) => {
    setActiveTab(key as AgentDiscoveryTab);
    setPage(1);
  };

  const tabItems = [
    { key: "all", label: t("chat.agentLanding.tabAll") },
    { key: "recent", label: t("chat.agentLanding.tabRecent") },
    { key: "favorites", label: t("chat.agentLanding.tabFavorites") },
  ];

  return (
    <div className="flex h-full flex-col gap-4 overflow-y-auto p-6">
      <h1
        data-agent-landing-title
        className="text-[20px] leading-[28px] text-[#191919]"
      >
        {t("chat.agentLanding.discoverTitle")}
      </h1>

      <ConfigProvider>
        <Tabs
          activeKey={activeTab}
          onChange={handleTabChange}
          items={tabItems}
          className="[&_.ant-tabs-nav]:!mb-0 [&_.ant-tabs-tab]:!px-0 [&_.ant-tabs-tab+.ant-tabs-tab]:!ml-6"
        />
      </ConfigProvider>

      <div className="w-[360px] max-w-full">
        <Input
          value={search}
          maxLength={256}
          onChange={(event) => handleSearchChange(event.target.value)}
          placeholder={t("chat.agentLanding.searchPlaceholderName")}
          prefix={
            <SearchIcon className="size-3.5 text-[#808080]" aria-hidden />
          }
        />
      </div>

      {isLoading || normalizedSearch !== querySearch ? (
        <p role="status">{t("chat.chat.loadingAgents")}</p>
      ) : isError ? (
        <div role="alert">
          <p>{t("agentConfig.agents.publishedListFetchFailed")}</p>
          <button type="button" onClick={() => void refetch()}>
            {t("chat.threadList.retry")}
          </button>
        </div>
      ) : pageAgents.length > 0 ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {pageAgents.map((agent) => (
            <AgentCard
              key={agent.agent_id}
              agent={agent}
              isFavorite={favoriteIdSet.has(agent.agent_id)}
              onSelect={handleSelectAgent}
              onToggleFavorite={toggleFavorite}
            />
          ))}
        </div>
      ) : (
        <EmptyState activeTab={activeTab} />
      )}

      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-6 text-[14px] text-[#191919]">
          <span>
            {t("chat.agentLanding.totalCount", { count: totalCount })}
          </span>
        </div>
        <ConfigProvider locale={antdLocale}>
          <Pagination
            current={page}
            pageSize={pageSize}
            total={totalCount}
            showSizeChanger
            showQuickJumper
            pageSizeOptions={[10, 12, 20, 50]}
            className="[&_.ant-pagination-options]:!contents [&_.ant-pagination-options>.ant-select]:!order-first [&_.ant-pagination-options>.ant-select]:!mx-2 [&_.ant-pagination-options-quick-jumper]:!order-last [&_.ant-pagination-options-quick-jumper]:!ml-2"
            onChange={(nextPage, nextPageSize) => {
              setPage(nextPageSize === pageSize ? nextPage : 1);
              setPageSize(nextPageSize);
            }}
          />
        </ConfigProvider>
      </div>
    </div>
  );
};

interface AgentCardProps {
  agent: PublishedAgent;
  isFavorite: boolean;
  onSelect: (agent: PublishedAgent) => void;
  onToggleFavorite: (agentId: number) => void;
}

function AgentCard({
  agent,
  isFavorite,
  onSelect,
  onToggleFavorite,
}: AgentCardProps) {
  const { t } = useTranslation();
  const Icon = getAgentIcon(agent);
  const displayName = agent.display_name || agent.name;
  const firstTag = agent.tags?.[0];

  const menuItems: MenuProps["items"] = [
    {
      key: "newSession",
      label: t("chat.agentLanding.newSession"),
    },
    {
      key: "favorite",
      label: isFavorite
        ? t("chat.agentLanding.unfavorite")
        : t("chat.agentLanding.favorite"),
    },
  ];

  const handleMenuClick: MenuProps["onClick"] = ({ key, domEvent }) => {
    domEvent.stopPropagation();
    if (key === "newSession") {
      onSelect(agent);
      return;
    }
    if (key === "favorite") {
      onToggleFavorite(agent.agent_id);
    }
  };

  const handleCardKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onSelect(agent);
    }
  };

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => onSelect(agent)}
      onKeyDown={handleCardKeyDown}
      className="flex cursor-pointer flex-col rounded-[8px] border border-solid border-[#c9c9c9] bg-[#fff] p-4 text-left transition-colors hover:border-[#2673e5]"
    >
      <div className="flex items-start gap-3">
        <div className="flex size-10 shrink-0 items-center justify-center rounded-full bg-primary/10">
          <Icon className="size-5 text-primary" aria-hidden />
        </div>
        <p
          title={displayName}
          className="min-w-0 flex-1 truncate pt-2 text-[16px] font-bold leading-[24px] text-[#1a1a1a]"
        >
          {displayName}
        </p>
        <span className="shrink-0">
          <Dropdown
            menu={{ items: menuItems, onClick: handleMenuClick }}
            trigger={["click"]}
          >
            <button
              type="button"
              aria-label={t("chat.agentLanding.cardMenu")}
              onClick={(event) => event.stopPropagation()}
              onKeyDown={(event) => event.stopPropagation()}
              className="flex size-6 cursor-pointer items-center justify-center rounded-[4px] text-[#191919] hover:bg-[#f0f0f0]"
            >
              <MoreHorizontal className="size-4" aria-hidden />
            </button>
          </Dropdown>
        </span>
      </div>
      <p className="mt-2 line-clamp-2 text-[14px] leading-[22px] text-[#777777]">
        {agent.description}
      </p>
      {firstTag && (
        <span className="mt-3 inline-flex w-fit rounded-[4px] bg-[#f0f0f0] px-2 py-0.5 text-[12px] leading-[20px] text-[#808080]">
          {firstTag}
        </span>
      )}
    </div>
  );
}

interface EmptyStateProps {
  activeTab: AgentDiscoveryTab;
}

function EmptyState({ activeTab }: EmptyStateProps) {
  const { t } = useTranslation();

  if (activeTab === "favorites") {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <Star className="mb-3 size-10 text-muted-foreground/50" aria-hidden />
        <p className="text-sm text-muted-foreground">
          {t("chat.agentLanding.emptyFavorites")}
        </p>
        <p className="mt-1 text-xs text-muted-foreground/70">
          {t("chat.agentLanding.emptyFavoritesHint")}
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-col items-center justify-center py-12 text-center">
      <SearchIcon
        className="mb-3 size-10 text-muted-foreground/50"
        aria-hidden
      />
      <p className="text-sm text-muted-foreground">
        {t("chat.agentLanding.noMatchingAgents")}
      </p>
      <p className="mt-1 text-xs text-muted-foreground/70">
        {t("chat.agentLanding.tryAnotherSearch")}
      </p>
    </div>
  );
}

export function AgentLandingEmptyState() {
  const { t } = useTranslation();
  const router = useRouter();

  const handleCreateAgent = () => {
    router.push("/agents");
  };

  return (
    <div className="flex h-full items-center justify-center overflow-y-auto px-4 py-8">
      <div className="flex w-full max-w-md flex-col items-center gap-6 text-center">
        <div className="flex size-16 items-center justify-center rounded-full bg-primary/10">
          <SparklesIcon className="size-8 text-primary" aria-hidden />
        </div>
        <div className="space-y-2">
          <h1 className="text-2xl font-bold text-foreground">
            {t("chat.agentLanding.noAgents")}
          </h1>
          <p className="text-sm text-muted-foreground">
            {t("chat.agentLanding.noAgentsDescription")}
          </p>
        </div>
        <button
          type="button"
          onClick={handleCreateAgent}
          className="h-8 w-full cursor-pointer rounded-[4px] bg-[#0067d1] text-[14px] text-white"
        >
          {t("chat.agentLanding.createAgent")}
        </button>
      </div>
    </div>
  );
}
