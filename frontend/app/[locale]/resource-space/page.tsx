// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { ConfigProvider, Result, Spin, Tabs } from "antd";
import antdEnUs from "antd/locale/en_US";
import antdZhCn from "antd/locale/zh_CN";
import { getRepositoryTabAccess } from "@/lib/resourceTabs";
import { Bot, Puzzle, ShieldCheck, Sparkles } from "lucide-react";
import { useTranslation } from "react-i18next";
import { RepositoryPresentationContext } from "@/hooks/useRepositoryPresentation";
import { useQueryClient } from "@tanstack/react-query";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import {
  RESOURCE_REPOSITORY_PERMISSION_ROUTE,
  REPOSITORY_DEPLOYMENT_FILTERS,
  REPOSITORY_OWNERSHIP_FILTERS,
} from "@/const/resourceRepository";
import {
  buildResourceRepositoryHref,
  parseResourceRepositoryTarget,
} from "@/lib/resourceRepositoryRoutes";
import type {
  ResourceRepositoryTarget,
  ResourceRepositoryView,
} from "@/types/resourceRepository";
import { AgentSpace } from "./agent-space";
import { SkillSpace } from "./skill-space";
import { MySkill } from "./my-skill";
import { McpSpace, useMcpSpaceController } from "./mcp-space";
import { MyMcp } from "./my-mcp";
import ResourceReviewCenter from "./components/ResourceReviewCenter";
import "./resource-space.css";

const quickFilterLabels = {
  all: "repository.mine.filter.all",
  created: "repository.mine.filter.created",
  others: "repository.mine.filter.others",
  remote_link: "mcpTools.deploymentType.remoteLink",
  container: "mcpTools.deploymentType.container",
  api: "mcpTools.deploymentType.api",
} as const;

// Keep the two fixed view tabs content-sized to avoid overflow measurement flicker.
const viewTabsClassName =
  "shrink-0 [&_.ant-tabs-nav-operations]:!hidden [&>.ant-tabs-nav]:!mb-0 [&>.ant-tabs-nav]:before:!border-0";

const filterTabsClassName = [
  "[&>.ant-tabs-nav]:!mb-0 [&>.ant-tabs-nav]:before:!border-0 [&_.ant-tabs-ink-bar]:!hidden",
  "[&_.ant-tabs-tab]:!rounded-full [&_.ant-tabs-tab]:!px-2.5 [&_.ant-tabs-tab]:!py-1 [&_.ant-tabs-tab]:!text-muted-foreground",
  "[&_.ant-tabs-tab:hover]:!bg-primary/5 [&_.ant-tabs-tab:hover]:!text-primary",
  "[&_.ant-tabs-tab-active]:!bg-primary/10 [&_.ant-tabs-tab-active_.ant-tabs-tab-btn]:!text-primary",
].join(" ");

function McpContent({
  view,
  sortByPublished,
}: {
  view: ResourceRepositoryView;
  sortByPublished: boolean;
}) {
  const controller = useMcpSpaceController(view, sortByPublished);
  return (
    <>
      {view === "mine" ? (
        <MyMcp {...controller.mineProps} />
      ) : (
        <McpSpace {...controller.repositoryProps} />
      )}
      {controller.dialogs}
    </>
  );
}

export default function ResourceRepositoryPage() {
  const { t, i18n } = useTranslation("common");
  const { locale } = useParams<{ locale: string }>();
  const router = useRouter();
  const params = useSearchParams();
  const pendingChanges = useRef<Record<string, string | null> | null>(null);
  const updateQuery = useCallback(
    (changes: Record<string, string | null>, replace = false) => {
      const scheduled = pendingChanges.current !== null;
      pendingChanges.current = { ...pendingChanges.current, ...changes };
      if (scheduled) return;
      queueMicrotask(() => {
        const batch = pendingChanges.current;
        pendingChanges.current = null;
        if (!batch) return;

        const current = new URL(window.location.href);
        const next = current.searchParams;
        const previous = next.toString();
        Object.entries(batch).forEach(([key, value]) =>
          value === null ? next.delete(key) : next.set(key, value)
        );
        const query = next.toString();
        if (query === previous) return;
        const href = `${current.pathname}${query ? `?${query}` : ""}${current.hash}`;
        if (replace) router.replace(href);
        else router.push(href);
      });
    },
    [router]
  );
  const presentation = useMemo(
    () => ({
      layout:
        params.get("layout") === "list"
          ? ("list" as const)
          : ("cards" as const),
      resourceType: params.get("tab") || "agent",
      query: params,
      updateQuery,
    }),
    [params, updateQuery]
  );

  const { user, isAuthzReady, canAccessRoute, hasPermission } =
    useAuthorizationContext();
  const queryClient = useQueryClient();
  const identity = `${user?.id}:${user?.tenantId}:${user?.roles?.join(",") ?? user?.role}`;
  const [preparedIdentity, setPreparedIdentity] = useState<string | null>(null);
  useEffect(() => {
    queryClient.removeQueries({
      predicate: ({ queryKey }) =>
        /repository|myEditable|mcp|skills|resourceReview/i.test(
          String(queryKey[0])
        ),
    });
    // eslint-disable-next-line react-hooks/set-state-in-effect -- Mount children only after identity caches have been cleared.
    setPreparedIdentity(identity);
  }, [identity, queryClient]);
  if (!isAuthzReady || preparedIdentity !== identity)
    return (
      <div className="flex h-full items-center justify-center">
        <Spin />
      </div>
    );
  if (!canAccessRoute(RESOURCE_REPOSITORY_PERMISSION_ROUTE))
    return <Result status="403" title={t("resourceCenter.accessDenied")} />;
  const parsed = parseResourceRepositoryTarget(params);
  if (!parsed.valid)
    return <Result status="404" title={t("resourceCenter.invalidTarget")} />;
  const { availableTabs, canBrowse, canOpenMine } = getRepositoryTabAccess(
    hasPermission,
    user?.hiddenTabs
  );
  const tab = params.get("tab") ? parsed.target.tab : availableTabs[0];
  const defaultView = (key: string) =>
    canOpenMine(key) && !canBrowse(key) ? "mine" : "repository";
  const view = parsed.target.view ?? defaultView(tab);
  if (
    !availableTabs.includes(tab) ||
    (tab !== "review" && !(view === "mine" ? canOpenMine(tab) : canBrowse(tab)))
  )
    return <Result status="403" title={t("resourceCenter.accessDenied")} />;
  const target = { ...parsed.target, tab };
  const showViewTabs = canOpenMine(tab) && canBrowse(tab);
  const filterKey = target.tab === "mcp" ? "deployment" : "ownership";
  const filterValues =
    target.tab === "mcp"
      ? REPOSITORY_DEPLOYMENT_FILTERS
      : REPOSITORY_OWNERSHIP_FILTERS;
  const activeFilter =
    filterValues.find((value) => value === params.get(filterKey)) ?? "all";
  const navigate = (next: ResourceRepositoryTarget) => {
    pendingChanges.current = null;
    router.push(buildResourceRepositoryHref(locale || "en", next));
  };
  const icons = {
    agent: <Bot size={16} />,
    mcp: <Puzzle size={16} />,
    skill: <Sparkles size={16} />,
    review: <ShieldCheck size={16} />,
  };
  return (
    <ConfigProvider
      drawer={{ mask: { closable: true } }}
      modal={{ mask: { closable: true } }}
      locale={i18n.language?.startsWith("zh") ? antdZhCn : antdEnUs}
      theme={{
        token: {
          colorPrimary: "#0067d1",
          colorText: "#191919",
          borderRadius: 4,
          controlHeight: 32,
          fontSize: 14,
        },
      }}
    >
      <main
        className="resource-space flex h-full min-h-0 flex-col bg-background p-6"
        data-testid="resource-repository"
        data-resource-type={target.tab}
      >
        <h1 className="mb-4 text-xl font-medium leading-7 tracking-normal text-[#191919]">
          {t("resourceCenter.title")}
        </h1>
        <Tabs
          activeKey={target.tab}
          onChange={(tab) =>
            navigate({
              tab: tab as ResourceRepositoryTarget["tab"],
              view: defaultView(tab),
            })
          }
          items={availableTabs.map((tab) => ({
            key: tab,
            label: (
              <span className="flex items-center gap-1.5">
                {icons[tab]}
                {t(`resourceCenter.tab.${tab}`)}
              </span>
            ),
          }))}
        />
        {target.tab !== "review" && (
          <div className="mb-3 flex min-h-[38px] shrink-0 flex-wrap items-center gap-x-5 gap-y-2">
            {showViewTabs && (
              <>
                <Tabs
                  className={viewTabsClassName}
                  tabBarGutter={20}
                  size="small"
                  activeKey={view}
                  onChange={(value) =>
                    navigate({
                      tab: target.tab,
                      view: value as ResourceRepositoryView,
                    })
                  }
                  items={[
                    { key: "repository", label: t("resourceCenter.all") },
                    { key: "mine", label: t("resourceCenter.mine") },
                  ]}
                />
                <span
                  aria-hidden="true"
                  className="h-5 w-px shrink-0 bg-border"
                />
              </>
            )}
            <div
              className="min-w-0 max-w-full"
              role="group"
              aria-label={t(
                target.tab === "mcp"
                  ? "mcpTools.deploymentType.label"
                  : "repository.mine.filter.ownership"
              )}
            >
              <Tabs
                className={filterTabsClassName}
                tabBarGutter={4}
                size="small"
                activeKey={activeFilter}
                onChange={(value) =>
                  updateQuery({
                    [filterKey]: value === "all" ? null : value,
                    page: null,
                  })
                }
                items={filterValues.map((value) => ({
                  key: value,
                  label: t(quickFilterLabels[value]),
                }))}
              />
            </div>
          </div>
        )}
        <RepositoryPresentationContext.Provider value={presentation}>
          <div
            className="resource-repository-content min-h-0 flex-1 overflow-auto"
            key={`${identity}:${target.tab}:${view}`}
          >
            {target.tab === "agent" && <AgentSpace active />}
            {target.tab === "skill" &&
              (view === "mine" ? (
                <MySkill active />
              ) : (
                <SkillSpace
                  active
                  enhanced
                  sortByPublished={params.get("sort") === "latest"}
                />
              ))}
            {target.tab === "mcp" && (
              <McpContent
                view={view}
                sortByPublished={params.get("sort") === "latest"}
              />
            )}
            {target.tab === "review" && (
              <ResourceReviewCenter target={target} />
            )}
          </div>
        </RepositoryPresentationContext.Provider>
        {target.tab !== "review" && target.repositoryId && (
          <ResourceReviewCenter
            detailOnly
            target={{ ...target, resourceType: target.tab }}
          />
        )}
      </main>
    </ConfigProvider>
  );
}
